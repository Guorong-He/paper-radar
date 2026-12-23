"""Hosted edition build. All input is public. Downloaded papers stay on the runner."""
from __future__ import annotations
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from dataclasses import fields
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from urllib.parse import urlsplit, urljoin, quote
from collections import Counter
import hashlib, html, json, logging, os, re, shutil, sys, time
import requests
from PIL import Image
from pypdf import PdfReader
from paper_radar.models import Paper, PaperAnalysis
from paper_radar.config import load_profile
from paper_radar.tagging import candidate_audit, enrich_papers
from paper_radar.scoring import score_papers
from paper_radar.venues import allowed_publication, conference_name, proceedings_link
from paper_radar.evidence import title_on_first_page
from paper_radar.publisher_assets import publisher_figure_candidates
from paper_radar.packet import export_research_packet, load_research_packet, load_analyses, load_issue_editorial
from paper_radar.rendering import render_outputs
from paper_radar.export import export_digest
from paper_radar.publishing import (choose_key_figure_caption, is_verified_figure_one_caption,
                                    build_static_site)

HERE=Path(__file__).resolve().parent
ROOT=Path(os.environ.get("GITHUB_WORKSPACE",HERE.parents[1])).resolve()
PROFILE=json.loads((HERE/"config/profile.json").read_text())
BASE="https://guorong-he.github.io/paper-radar/"
TODAY=datetime.now(ZoneInfo("Asia/Shanghai")).date()
JOURNALS={s.casefold():s for s in PROFILE["preferred_venues"] if s not in PROFILE["conference_tracks"]}
TOP=PROFILE['tier1_broad_venues']
ALLOWED={"www.nature.com","nature.com","www.science.org","science.org","arxiv.org","europepmc.org",
         "pmc-oa-opendata.s3.amazonaws.com","pmc-oa-opendata.s3.us-east-1.amazonaws.com",
         "www.ebi.ac.uk","pmc.ncbi.nlm.nih.gov","cdn.ncbi.nlm.nih.gov","www.ncbi.nlm.nih.gov",
         "media.springernature.com","static-content.springer-cdn.net","api.crossref.org",
         "researchsquare.com","assets-eu.researchsquare.com","openreview.net","proceedings.mlr.press",
         "www.roboticsproceedings.org","roboticsproceedings.org","openaccess.thecvf.com","www.ecva.net",
         "proceedings.neurips.cc","papers.nips.cc","link.springer.com","ieeexplore.ieee.org",
         "guorong-he.github.io","export.arxiv.org","api.openalex.org","api.semanticscholar.org"}
logging.getLogger("pypdf").setLevel(logging.ERROR)

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def read(p):
    return json.loads(Path(p).read_text())

def save(p, data):
    f=Path(p)
    f.parent.mkdir(parents=True,exist_ok=True)
    f.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")

def safe(url, transit=False):
    u=urlsplit(url)
    allowed=u.hostname in ALLOWED or (transit and u.hostname=="idp.nature.com" and u.path in ("/authorize","/transit"))
    return u.scheme=="https" and allowed and not (u.username or u.password or u.port) and not re.search(r"[<>\\\s]",url)

def download(url,limit=110_000_000):
    require(safe(url),"unapproved source")
    with requests.Session() as session:
        return fetch(session,url,limit)

def fetch(session,url,limit):
    for n in range(3):
        try:
            current=url
            for redirect in range(7):
                require(safe(current,transit=urlsplit(url).hostname in ("www.nature.com","nature.com")),"unapproved redirect")
                with session.get(current,headers={"User-Agent":"PaperRadar/2.0 (public research digest)"},stream=True,timeout=(7,30),allow_redirects=False) as r:
                    if r.is_redirect:
                        current=urljoin(current,r.headers['Location'])
                        continue
                    require(safe(current),"intermediate host returned content")
                    r.raise_for_status()
                    data=bytearray()
                    for block in r.iter_content(65536):
                        data.extend(block)
                        require(len(data)<=limit,"source too large")
                    return bytes(data)
            raise ValueError("redirect limit")
        except requests.RequestException as exc:
            if n==2 or getattr(exc.response,'status_code',0) in (401,403,404):
                raise ValueError(f"fetch failed {urlsplit(url).hostname} {getattr(exc.response,'status_code',0)}") from None
            time.sleep(3**(1+n))
    raise ValueError("download failed")

def key(s):
    return re.sub(r"[^a-z0-9]","",s.casefold())

def identities(row):
    identifiers={key(row["title"])}
    for tag in ("doi","paper_id","url","pdf_url"):
        item=str(row.get(tag) or '').lower()
        doi=re.search(r'10\.\d{4,9}/[^?#\s]+',item)
        if doi:
            identifiers.add(doi[0].removesuffix(".pdf"))
        ax=re.search(r'arxiv(?:\.org/(?:abs|pdf)/|:)(\d{4}\.\d{4,5})',item)
        if ax:
            identifiers.add("arxiv:"+ax[1])
    return identifiers

def history(day):
    past=set()
    for file in (ROOT/'issues').glob('????-??-??/research_packet.json'):
        if file.parent.name >= str(day):
            continue
        data=read(file)
        for row in data if isinstance(data,list) else data['papers']:
            past.update(identities(row))
    return past

def blocked(ids):
    return any(hashlib.sha256(s.encode()).hexdigest() in PROFILE.get("archive_blocklist",[]) for s in ids)

def nonresearch(title):
    return re.match(r"(?i)^(?:(?:author |publisher )?correction\b|editorial\b|retraction\b|review\b|erratum\b|perspective:|expression of concern\b)",title.strip())

def target():
    sunday=TODAY+timedelta(days=6-TODAY.weekday())
    return sunday

def mode_for(today,live,due,has_draft,on_push=False):
    # New work never changes the issue due for delivery. Test in scratch
    # through Thursday, then promote the checked pages on Friday or later.
    if has_draft and live<due and today>=due-timedelta(days=2):
        return "publish"
    if has_draft and on_push:
        return "preview"
    if live>=due:
        return "replay" if on_push else "verify"
    return "waiting"

def tier(p):
    if p.source=="arxiv":
        return "preprint"
    return "tier1" if p.venue in TOP else "tier2"

def normalize(doi):
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)","",doi.strip().lower())

def strip(s):
    return " ".join(html.unescape(re.sub(r'<[^>]*>'," ",html.unescape(s or ""))).split())

def doi_ok(doi,venue):
    if venue in PROFILE["conference_tracks"]:
        return True
    return doi.startswith("10.1038/" if venue.startswith("Nature") else "10.1126/")

def feed(group,topic,days):
    journals=' OR '.join('JOURNAL:"'+s+'"' for s in group)
    words=' OR '.join('TITLE_ABS:'+w for w in topic)
    q=f'({journals}) AND ({words}) AND FIRST_PDATE:[{TODAY-timedelta(days=days)} TO {TODAY}] NOT PUB_TYPE:"Review"'
    url="https://www.ebi.ac.uk/europepmc/webservices/rest/search?format=json&resultType=core&pageSize=180&sort=FIRST_PDATE_D%20desc&query="+quote(q)
    try:
        data=json.loads(download(url))
        return data["resultList"]["result"]
    except Exception as exc:
        print("Feed skipped",group[0],type(exc).__name__)
        return []

def discover(day):
    # Split the independent journal groups, so no single source consumes the whole budget.
    groups=[TOP,["Nature Communications","Science Advances"],[s for s in JOURNALS.values() if s not in TOP+["Nature Communications","Science Advances"]]]
    domains=[['robot*','"autonomous navigation"','"unmanned aerial"','"embodied intelligence"','"visual odometry"'],
             ['"electronic skin"','"tactile sensing"','"soft actuator"','"artificial muscle"','"path integration"','"visual homing"','"neural compass"','"haptic feedback"','"event camera"','"bioinspired navigation"']]
    with ThreadPoolExecutor(3) as pool:
        chunks=list(pool.map(lambda a:feed(*a),[(g,t,1095 if g==TOP else 365) for g in groups for t in domains]))
    require(any(chunks),"no live publication data")
    old=history(day)
    papers={}
    refs={}
    for records in chunks:
        for row in records:
            venue=JOURNALS.get(row.get("journalInfo",{}).get("journal",{}).get("title","").casefold())
            doi=normalize(row.get('doi',''))
            if not venue or not doi_ok(doi,venue) or doi in papers or row.get("isRetracted")=="Y":
                continue
            title=strip(row.get("title","")).rstrip(".")
            when=date.fromisoformat(row.get('firstPublicationDate') or '1970-01-01')
            if not title or nonresearch(title) or not day-timedelta(days=1095)<=when<=TODAY or {doi,key(title)} & old or blocked({doi,key(title)}):
                continue
            p=Paper("crossref",doi,title,strip(row.get("abstractText","")),[],when,venue=venue,doi=doi)
            if not candidate_audit(p,PROFILE)["accepted"]:
                continue
            papers[doi]=p
            refs[doi]=row.get('pmcid') or ""
    ranked=score_papers(enrich_papers(papers.values(),PROFILE),PROFILE,day)
    ranked.sort(key=lambda s:((day-s.paper.published_at).days>30,(day-s.paper.published_at).days>90,
                              -s.score.relevance_score,-s.score.total_score,-s.paper.published_at.toordinal()))
    out=[]
    for group in ("tier1","tier2"):
        selected=[s.paper for s in ranked if tier(s.paper)==group]
        for p in selected[:36]:
            url='https://doi.org/'+p.doi
            if p.doi.startswith("10.1038/"):
                url="https://www.nature.com/articles/"+p.doi.split('/')[1]
            elif refs[p.doi]:
                url="https://pmc.ncbi.nlm.nih.gov/articles/"+refs[p.doi]+"/"
            out.append(dict(doi=p.doi,title=p.title,date=str(p.published_at),venue=p.venue,tier=group,
                            route=candidate_audit(p,PROFILE)["evidence_route"],url=url))
    counts=Counter(r['tier'] for r in out)
    require(counts['tier1']>=2 and counts['tier2']>=3,"insufficient formal metadata, retain previous pool")
    print("Europe PMC records",sum(map(len,chunks)),"eligible",len(ranked),"shortlist",dict(counts))
    return {"issue_date":str(day),"as_of":str(TODAY),"metadata_only":True,"candidates":out}

def validate_mix(rows):
    counts=Counter(tier(p) for p in rows)
    require(len(rows)==6 and counts["tier1"]==2 and 3<=counts["tier2"]<=4 and counts["preprint"]<=1,"formal mix")
    require(len({key(p.title) for p in rows})==6,"repeated title")

def primary(item):
    doi=normalize(item["doi"])
    track=conference_name(item.get('venue',''),PROFILE['conference_tracks'])
    if doi.startswith("arxiv:"):
        ax=doi[6:]
        require(re.fullmatch(r'\d{4}\.\d{4,5}',ax) and item.get("preprint_reason"),"preprint not justified")
        from xml.etree import ElementTree
        root=ElementTree.fromstring(download("https://export.arxiv.org/api/query?id_list="+ax))
        ns="{http://www.w3.org/2005/Atom}"
        article=root.find(ns+"entry")
        require(article is not None and not article.findtext("{http://arxiv.org/schemas/atom}doi"),"formal publication must take priority")
        return Paper("arxiv",ax,strip(article.findtext(ns+"title")),strip(article.findtext(ns+"summary")),
                    [a.findtext(ns+"name") for a in article.findall(ns+"author")],date.fromisoformat(article.findtext(ns+"published")[:10]),
                    venue="arXiv",url="https://arxiv.org/abs/"+ax,pdf_url="https://arxiv.org/pdf/"+ax)
    if track:
        require(item.get("main_track_verified") is True and proceedings_link(item.get("proceedings_url",""),track)
                and proceedings_link(item.get("fulltext_url",""),track),"no official proceedings")
        if not doi:
            uid=hashlib.sha256(item["proceedings_url"].encode()).hexdigest()[:24]
            return Paper("proceedings",uid,item["title"],"",item['authors'],date.fromisoformat(item['published_at']),
                         venue=track,url=item["proceedings_url"],pdf_url=item["fulltext_url"])
    require(re.fullmatch(r'10\.\d{4,9}/[a-z0-9./_()-]+',doi),"invalid DOI")
    cr=json.loads(download("https://api.crossref.org/works/"+doi))['message']
    venue=JOURNALS.get(cr['container-title'][0].casefold()) or conference_name(cr['container-title'][0],PROFILE['conference_tracks'])
    require(venue and (not track or track==venue) and doi_ok(doi,venue) and cr['DOI'].lower()==doi,"wrong venue or DOI")
    require(bool(track)==(venue in PROFILE['conference_tracks']),"missing main track proof")
    require(cr['type'] in ("journal-article","proceedings-article") and not cr.get("update-to"),"not primary research")
    require(not any("retract" in str(t.get("type","")).lower() for t in cr.get("updated-by",[])),"retracted")
    parts=(cr.get("published-online") or cr.get('published') or cr.get('published-print'))['date-parts'][0]
    require(len(parts)==3,"missing publication date")
    title=strip(cr["title"][0])
    require(not nonresearch(title),"non-primary article")
    authors=[(a.get('given','')+' '+a.get('family',a.get('name',''))).strip() for a in cr.get('author',[])]
    return Paper('crossref',doi,title,strip(cr.get('abstract','')),authors,date(*parts),venue=venue,doi=doi,
                 url='https://doi.org/'+doi,pdf_url=item["fulltext_url"])

def stable(p):
    return p.source+":"+p.source_id

def pmc_source(url):
    u=urlsplit(url)
    if u.hostname=="pmc.ncbi.nlm.nih.gov":
        m=re.fullmatch(r"/articles/(PMC\d+)/pdf/[^/]+\.pdf",u.path,re.I)
        if m:return m[1].upper(),"1"
    if u.hostname in ("pmc-oa-opendata.s3.amazonaws.com","pmc-oa-opendata.s3.us-east-1.amazonaws.com"):
        m=re.fullmatch(r"/(PMC\d+)\.(\d+)/\1\.\2\.pdf",u.path)
        require(m,"PMC main PDF path required")
        return m[1],m[2]
    return None

def public_fulltext(p):
    # Use PMC's open data distribution for automation. Viewer URLs may serve
    # an HTML page with status 200. Bind PDF and artwork to the same version.
    source=pmc_source(p.pdf_url)
    if source:
        pmc,num=source
        prefix=f"https://pmc-oa-opendata.s3.amazonaws.com/{pmc}.{num}/"
        base=prefix+f"{pmc}.{num}"
        meta=json.loads(download(base+".json",1_000_000))
        require(meta["pmcid"]==pmc and str(meta["version"])==num and normalize(meta["doi"])==p.doi,
                "PMC version or DOI mismatch")
        require(not meta.get("is_retracted",False),"retracted PMC item")
        p.pdf_url=base+".pdf"
        if re.fullmatch(r"10\.1126/sciadv\.[a-z0-9]+",p.doi):
            p.raw["pmc_figure"]=prefix+p.doi.split("/")[1]+"-f1.webp"
        print("Matched PMC open data",pmc,"version",num)
    return download(p.pdf_url)

def pdf_text(p, data):
    require(data.lstrip().startswith(b"%PDF"),"not a PDF")
    pdf=PdfReader(BytesIO(data))
    require(2<=len(pdf.pages)<=160,"unexpected page count")
    pages=[(x.extract_text() or '') for x in pdf.pages]
    require(title_on_first_page(p.title,pages[0]),"PDF title mismatch")
    require(not re.match(r"(?is)^\s*(supplementary (material|info)|supporting information)",pages[0]),"supplement")
    text="\n".join(pages)
    require(len(text.strip())>=3000,"missing full text")
    caption=choose_key_figure_caption(text)
    require(caption and re.match(r'^(Fig\.?|Figure)\s*1\s*[.:|]',caption,re.I),"no verified Figure 1 caption")
    return text, caption, pages

def figure(p,item,data,pages):
    target=Path("output/figures")/(hashlib.sha256(stable(p).encode()).hexdigest()[:24]+"_fig1.png")
    target.parent.mkdir(parents=True,exist_ok=True)
    original=p.raw.get("pmc_figure")
    if original:
        try:
            with Image.open(BytesIO(download(original,15_000_000))) as img:
                img.convert("RGB").save(target)
            print("Verified standalone Figure 1 from PMC")
        except Exception:
            require(item.get("crop"),"PMC Figure 1 unavailable and missing PDF crop")
            original=None
    if not original and item.get('crop'):
        import pypdfium2
        idx=item["figure_page"]-1
        require(0<=idx<len(pages) and re.search(r"(?im)^\s*(Fig\.?|Figure)\s*1\s*[:.|]",pages[idx]),"wrong Figure 1 page")
        x0,y0,x1,y1=item['crop']
        require(0<=x0<x1<=1 and 0<=y0<y1<=1,"crop bounds")
        doc=pypdfium2.PdfDocument(data)
        page=doc[idx]
        image=page.render(scale=2.5).to_pil()
        w,h=image.size
        image.crop((round(x0*w),round(y0*h),round(x1*w),round(y1*h))).convert("RGB").save(target)
        page.close()
        doc.close()
    elif not original:
        for url in publisher_figure_candidates(p,1):
            try:
                with Image.open(BytesIO(download(url,15_000_000))) as im:
                    im.convert('RGB').save(target)
                break
            except Exception:
                continue
    require(target.is_file(),"provide page and crop for missing Figure 1")
    with Image.open(target) as im:
        im.verify()
    p.key_figure_path=str(target)

def analysis(a):
    require(set(a)=={f.name for f in fields(PaperAnalysis)}, "analysis fields")
    for v in a.values():
        require(isinstance(v,str) and 5<=len(v.strip())<=650 and re.search('[一-鿿]',v)
                and not re.search(r'(?i)</?script|/Users/|@gmail|https?://|仅有摘要|暂无全文|待补充',v),"incomplete analysis")
    return a

def load_entry(row):
    require(row["visual_review"] is True and row["primary_research"] is True and row["fulltext_review"] is True,"editorial review missing")
    require(row.get('fit') in ('core','adjacent') and row["version"].strip(),"version and fit")
    p=primary(row)
    require(safe(p.pdf_url) and not re.search('(?i)(token|password|signature|secret|x-amz-)=',p.pdf_url),"public PDF required")
    require(allowed_publication(p.venue,p.source,PROFILE),"unapproved venue")
    data=public_fulltext(p)
    p.fulltext,p.key_figure_caption,pages=pdf_text(p,data)
    if not p.abstract or not candidate_audit(p,PROFILE)['accepted']:
        p.abstract=strip(p.abstract+" "+p.fulltext[:3500])
    enrich_papers([p],PROFILE)
    audit=candidate_audit(p,PROFILE)
    require(audit['accepted'] and not re.search(r'(?i)\b(review article|systematic review|meta-analysis|editorial|news & views)\b',p.fulltext[:220]),"not a primary research match")
    figure(p,row,data,pages)
    a=analysis(row["analysis"])
    if p.source=="arxiv":
        require(row["fit"]=="core" and '预印本' in a['evidence_summary'],"preprint disclosure")
    if p.source!='arxiv' and 'arxiv.org/' in p.pdf_url:
        require('作者稿' in a['evidence_summary'] or '预印本' in a['evidence_summary'],"author version disclosure")
    return p,a,audit["category"]

def edit(day,path):
    doc=read(path)
    require(doc.get("issue_date")==str(day) and len(doc["papers"])==6,"incorrect issue")
    require(sum(r.get("fit")=="core" for r in doc["papers"])>=5,"weak topic mix")
    papers=[]
    analyses={"_issue_editorial":doc["_issue_editorial"]}
    direct=0
    seen=history(day)
    for item in doc["papers"]:
        print("Validating record",len(papers)+1,"of 6")
        p,a,category=load_entry(item)
        ids=identities({"title":p.title,"doi":p.doi,"paper_id":stable(p),"pdf_url":p.pdf_url})
        require(not seen.intersection(ids) and not blocked(ids),"duplicate")
        seen.update(ids)
        require(day-timedelta(days=1095)<=p.published_at<=min(day,TODAY),"date out of range")
        if p.source=="arxiv":
            require(0<=(day-p.published_at).days<7,"preprint outside this issue week")
        if (day-p.published_at).days>90:
            require("旧文回看" in a["evidence_summary"] or "旧文回看" in a["email_summary"],"missing recency disclosure")
        papers.append(p)
        analyses[stable(p)]=a
        direct+=category=="direct_embodied"
    require(direct>=5,"insufficient direct studies")
    validate_mix(papers)
    scored=score_papers(papers,PROFILE,day)
    for paper in papers:
        paper.abstract="" # Never publish text extracted from a PDF for scoring.
    export_research_packet(scored,stable)
    save("output/analyses.json",analyses)

def replay(day):
    # Only for testing a previously published edition. No production promotion.
    source=ROOT/"issues"/str(day)
    packet=read(source/"research_packet.json")
    analyses=read(source/"analyses.json")
    past=history(day)
    reviewed=ROOT/'.github/radar/checks'/f'{day}.json'
    sample=read(reviewed) if reviewed.is_file() else {}
    if sample:
        require(sample["issue_date"]==str(day) and sample["figures_reviewed"]==6,"review from another issue")
    dynamic=0
    for row in packet:
        require(not identities(row).intersection(past),"archive overlap")
        past.update(identities(row))
        require(allowed_publication(row['venue'],row['source'],PROFILE) and is_verified_figure_one_caption(row['key_figure_caption']),"bad source")
        file=Path(row['key_figure_path'])
        require(file.parent==Path("figures"),"unexpected public asset")
        with Image.open(source/file) as im:
            im.verify()
        target=Path("output")/file
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source/file,target)
        row.update(key_figure_path=str(target),fulltext="")
        if sample and row.get("doi")==sample['doi']:
            p=primary({'doi':row['doi'],'fulltext_url':row['pdf_url']})
            payload=download(p.pdf_url)
            p.fulltext,caption,pages=pdf_text(p,payload)
            require(key(sample["figure_title"]) in key(caption) or key(sample["figure_title"]) in key(p.fulltext),"Figure 1 title mismatch")
            figure(p,{},payload,pages)
            row.update(fulltext=p.fulltext,key_figure_path=p.key_figure_path,key_figure_caption=caption)
            require("324" in sample["analysis"]["evidence_summary"],"expected denominator")
            analyses[row["paper_id"]]=analysis(sample["analysis"])
            dynamic+=1
    require(dynamic==int(bool(sample)),"missing reviewed sample")
    print("Replaying six published rows. Fresh independent analysis and source pairs:",dynamic)
    save("output/research_packet.json",packet)
    save("output/analyses.json",analyses)

def render(day):
    packet=load_research_packet()
    validate_mix([s.paper for s in packet])
    analyses=load_analyses("output/analyses.json")
    require(set(analyses)=={stable(x.paper) for x in packet},"analysis mismatch")
    export_digest(packet,analyses,stable)
    render_outputs(packet,analyses,stable,issue_date=day,issue_editorial=load_issue_editorial("output/analyses.json"))
    staged=Path("preview")
    for path in (ROOT/'issues').glob('????-??-??/research_packet.json'):
        if path.parent.name<str(day):
            dst=staged/'issues'/path.parent.name
            dst.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,dst/path.name)
    build_static_site(str(staged),day)
    for folder in (staged/'latest',staged/'issues'/str(day)):
        rows=read(folder/'research_packet.json')
        require(len(rows)==6 and not any("fulltext" in r for r in rows),"unsafe packet")
        hashes={hashlib.sha256((folder/r["key_figure_path"]).read_bytes()).hexdigest() for r in rows}
        require(len(hashes)==6,"repeated Figure 1")
        for file in folder.iterdir():
            if file.is_file():
                require(not re.search(r'/Users/|@gmail\.com|github_pat_|"fulltext"\s*:',file.read_text()),"sensitive content")
    print("Six studies, six distinct images, two rendered pages",day)

def output(key,value):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"],"a") as f:print(f"{key}={value}",file=f)
    print(key,value)

def main():
    live=date.fromisoformat(read(ROOT/'manifest.json')['issue_date'])
    due=target()
    when=max(due,live+timedelta(days=7))
    editor=ROOT/".github/radar/editions"/f"{when}.json"
    if sys.argv[1]=="collect":
        save(ROOT/'.github/radar/pool.json',discover(when))
        return
    if sys.argv[1]=="verify":
        slug=str(date.fromisoformat(sys.argv[2]))
        address=BASE+'issues/'+slug+'/'
        folder=ROOT/'issues'/slug
        for attempt in range(10):
            try:
                public=json.loads(download(address+"research_packet.json"))
                require(len(public)==6 and public==read(folder/"research_packet.json"),"packet not live")
                require(json.loads(download(BASE+"latest/research_packet.json"))==public,"latest not live")
                require(slug in download(BASE+'issues/').decode(),"missing from archive")
                require(download(address)==(folder/'index.html').read_bytes(),"stale issue")
                def check(row):
                    name=row['key_figure_path']
                    return download(address+name)==(folder/name).read_bytes()
                with ThreadPoolExecutor(4) as pool:require(all(pool.map(check,public)),"stale image")
                print("Verified public edition, archive and every image",address)
                return
            except Exception as e:
                print("Waiting for Pages",type(e).__name__)
                if attempt==9:raise
                time.sleep(18)
    require(sys.argv[1] in ("build","replay"),"invalid command")
    mode="replay" if sys.argv[1]=="replay" else mode_for(TODAY,live,due,editor.is_file(),os.environ.get("EVENT")=="push")
    if mode=="replay":
        replay(live)
        render(live)
    elif mode in ("publish","preview"):
        require(not (ROOT/"issues"/str(when)).exists(),"immutable archive")
        require(mode!="publish" or (live<when==due and TODAY.weekday()>=4),"premature publication")
        edit(when,editor)
        render(when)
    elif mode=="waiting":
        require(TODAY<due,"missing Sunday edition")
    output("mode",mode)
    output("date",when if mode in ("publish","preview") else live)
    output("public_date",when if mode=="publish" else live)

if __name__=="__main__":
    main()
