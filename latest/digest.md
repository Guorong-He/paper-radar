# Paper Radar Digest

## 1. Controlled flight of an insect-scale flapping-wing robot via integrated onboard sensing and computation
- Venue: Science Robotics
- Published: 2026-11-18
- Type: direct
- Tags: flapping_wing, micro_robot, drone
- Score: 0.5425
- Core insight: 给扑翼机器人留出 244 毫克载荷，就能把测量、估计和飞行控制一起带上天。
- Problem frame: 离开动作捕捉室，一台昆虫尺度的飞行器如何知道自己在往哪里漂？
- First principles: 地面纹理划过视野的速度同时受飞行高度、平移和转动影响。单靠光流，很难分清这三个量。
- Mechanism: 惯性测量提供转动信息，向下测距给光流补上尺度。机载微控制器用这些信号估计运动，以 480 Hz 运行控制回路。
- Boundary advanced: 1.29 克的扑翼平台能在没有外部定位的环境中受控飞行。供电和高层指令仍有外部依赖。
- Old problem: 微型平台能带起的电子设备有限，增加测量精度往往要付出升力代价。
- Why it works: 减轻电子模块和提高驱动器推力同时进行，留出了把测量转成动作修正的机载计算余量。
- True novelty: 作者把可用推力、传感器组合和闭环频率放进同一架实物验证，给出了小型扑翼机的系统设计实例。
- Evidence: 近 90 天补选。已发表于 Science Robotics，实验数字和图 1 取自作者预印本。7 秒的八字轨迹中，高度和位置均方根误差分别为 0.29 和 2.19 厘米。另有约 30 秒的人工高层指令飞行演示。

## 2. ALBATROSS: A bioinspired, aerially deployable, autonomous sailing sensor platform
- Venue: Science Robotics
- Published: 2026-09-30
- Type: direct
- Tags: bioinspired
- Score: 0.6675
- Core insight: 同一片翼在空中自转减速，落水扶正后又成了船帆。
- Problem frame: 把传感器空投到远处水面后，平台怎样在没有回收船协助的情况下继续航行？
- First principles: 下落需要耗散能量，航行需要从风中获取能量。翼面相对气流的朝向一变，两个阶段就能复用同一块结构。
- Mechanism: 平台靠配重在入水后自行扶正。气压高度趋稳、罗盘停止连续旋转后，控制器切换到航行模式，用定位和航向信息修正航线。
- Boundary advanced: 空投、扶正和水面导航分别得到实物验证。长期远海返航仍有待测试。
- Old problem: 单独携带降落伞和推进器会增加负载，还要处理落水后缠绕、展开和姿态恢复。
- Why it works: 自转翼和船帆分时工作，弱风下摆动的舵还能提供额外推力。
- True novelty: 机械结构完成扶正，传感器负责判断何时开始航行，减少了对主动变形机构的依赖。
- Evidence: 近 90 天补选，9 月 30 日发表。小型样机从 150 米高度空投，规则控制与强化学习航行试验使用尺寸大约高出 50% 的另一型号。两组结果不能合并成一次远海任务。

## 3. Learning-augmented robotic automation for real-world manufacturing
- Venue: Nature Communications
- Published: 2026-12-12
- Type: direct
- Tags: none
- Score: 0.535
- Core insight: 让固定轨迹负责搬运，让学习控制接手每次都略有不同的细线插接。
- Problem frame: 电机装配线上，线头的初始位置和弯曲程度都在变化，能否保留既有生产程序？
- First principles: 机械臂重复到达同一坐标，并不意味着柔软的线头也落在同一位置。控制器需要看到末端相对插孔的实际偏差。
- Mechanism: LARA 保留工位间的预设路径，在插线和焊接等环节加入腕部视觉伺服，另用三维感知监测人员进入工作区。
- Boundary advanced: 团队在实际产线上连续运行超过五小时，还记录了两次线缆脱位，让人能追溯失败发生在哪一步。
- Old problem: 固定程序容易受到线材形变影响，整条生产线都用示范学习又会把数据成本摊到许多稳定步骤上。
- Why it works: 只在偏差会改变操作结果的局部环节采集示范，每项任务的数据采集用时不到 20 分钟。
- True novelty: 把视觉修正嵌入可复用的工业流程，并按每次具体操作统计长时间运行下的失败。
- Evidence: 连续 5 小时 10 分钟处理 108 台电机，324 次操作中成功 322 次。99.4% 是单次操作成功率，不能直接当成整机合格率。

## 4. Self-powered infrared 2D Nb8PtSe20 sensors for nighttime unmanned aerial vehicle perception
- Venue: Nature Communications
- Published: 2026-12-01
- Type: direct
- Tags: drone
- Score: 0.685
- Core insight: 红外探测器的光电流可以有正负方向，恰好能表示边缘卷积需要的两种权重。
- Problem frame: 夜间无人机图像里，人往往只占几个像素。热信号能帮忙定位，但细小轮廓仍可能被背景吞没。
- First principles: 相邻区域的亮度差比绝对亮度更能提示边界。若探测环节就能让信号相减，后级模型就能直接利用这种差异。
- Mechanism: 室温下，Nb₈PtSe₂₀ 器件的零偏压光电流随照射位置与强度变化。作者把正负响应映射为卷积权重，再融合可见光和热红外特征。
- Boundary advanced: 器件测得的响应覆盖 671 纳米至 10.6 微米。目标检测收益来自数据集评测，整机飞行功耗仍未知。
- Old problem: 夜间单靠可见光难以分开目标与背景，直接加入热图像也可能遗漏微弱的空间变化。
- Why it works: 正负响应构成差分运算，增强热目标边缘，再由模型利用可见光纹理补充判断。
- True novelty: 器件物理特性对应到一个可以单独去掉的处理步骤，因此能比较卷积本身带来的收益。
- Evidence: 在 RGBTDronePerson 夜间小目标评测中，加入卷积后 mAP 从 45.82 提升到 50.76，增加 4.94 个百分点。零偏压只描述探测器工作条件。

## 5. Metasurface-empowered polarization LiDAR for multi-dimensional perception
- Venue: Nature Communications
- Published: 2026-12-05
- Type: direct
- Tags: none
- Score: 0.455
- Core insight: 当镜像和实物给出相似的距离读数时，回波的偏振状态能提供另一条线索。
- Problem frame: 隔着透明板观察场景，怎样判断点云中的障碍来自真实物体还是反射？
- First principles: 测距约束的是光路长度。同一光程可能经过不同界面，而界面反射会改变光的偏振状态。
- Mechanism: 超表面透镜把不同偏振分量分开，单次采集恢复完整斯托克斯参数。调频连续波测量同时给出距离和径向速度。
- Boundary advanced: 亚克力板实验展示了同深度目标和镜像的区分能力。道路上复杂的多次反射仍需单独验证。
- Old problem: 继续提高测距精度也难以分离光程相同的两路回波。
- Why it works: 偏振与光程携带不同信息，同一时刻采样减少了运动目标在多次测量之间发生错位的机会。
- True novelty: 把全偏振测量和相干测距测速放到同一次观测中，让深度相同的回波也有可比较的物理差异。
- Evidence: 作者报告测距精度 3.7 毫米、测速精度 3 毫米每秒，并展示了镜像区分实验。这两个精度值无法直接推算避障成功率。

## 6. Strain-localized luminescent e-skin for high-resolution pressure mapping and visual force feedback
- Venue: Nature Communications
- Published: 2026-05-26
- Type: direct
- Tags: none
- Score: 0.6901
- Core insight: 让压力只点亮接触处附近的薄膜，细小的受力边界就能直接显示出来。
- Problem frame: 手术训练中，操作者看得见工具，却难以判断夹持力集中在哪条边缘。
- First principles: 软材料受压后会向周围传递应变。即使读出足够细，扩散后的信号也很难还原原来的接触轮廓。
- Mechanism: eLuminator 用薄层结构限制应变扩散，把局部压力变成亮度变化，让操作者根据亮区的位置和强弱调整动作。
- Boundary advanced: 连续发光层能显示细小压力分布，实验包括模拟腹腔镜训练。反馈由人读取，尚未验证机器人自主调力。
- Old problem: 密集电极阵列会增加布线负担，厚的软感知层又会把锋利的接触边缘显示成模糊光斑。
- Why it works: 应变局限在接触附近，亮区的边界也就更接近真实受力范围。
- True novelty: 器件把受力、空间定位和可视反馈合在同一层结构中，无需给每一个显示位置独立布线。
- Evidence: 旧文回看，5 月 26 日发表。压力成像分辨率达 30 微米，约 847 dpi。实验使用 150 伏、1 千赫交流驱动，移植到小型夹爪前需核算驱动和绝缘成本。
