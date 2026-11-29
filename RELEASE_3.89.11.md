# PitGuard V3.89.11 当前版本基线与验证说明

发布日期基线：2026-11-27 主分支整合。
软件版本：3.89.11。
源码基线：b47520f346b0ea63acbee2b5caca87c86aa7acfb。
正式施工图发行：关闭。

## 1. 版本合同

当前软件版本由以下文件共同声明，必须完全一致：
- apps/web/package.json
- apps/web/package-lock.json 顶层与根 package
- services/api/pyproject.toml
- services/api/uv.lock 中 pitguard-api 根包
- services/api/app/version.py
- README 与 CHANGELOG 当前版本标题

Agent catalog 的 softwareVersion 直接读取 app.version.SOFTWARE_VERSION，避免手工维护产生漂移。

RELEASE_SOURCE_MANIFEST.json 和 RELEASE_3.88.0.md 是 V3.88.0 历史发布证据。它们保留原版本身份，不参与当前 main 分支的文件闭合校验。当前代码不得通过改写历史清单来掩盖版本演进。

## 2. 测试入口

- Linux/macOS：RUN_CURRENT_VERIFY.sh
- Windows：RUN_CURRENT_VERIFY.bat
- 后端快速回归：scripts/test-backend.sh fast
- 后端隔离回归：scripts/test-backend.sh full-isolated
- 前端测试与构建：scripts/test-frontend.sh

后端测试源统一为 verification/tests/。旧脚本中不存在的 services/api/tests/ 路径和 V3.2—V3.31 历史测试节点已从当前测试入口移除。

## 3. 本次代码边界

本次变更只处理版本一致性、测试入口、Agent catalog 版本来源和当前发布说明，不修改岩土参数、土压力公式、结构求解器、稳定验算、配筋算法或正式发行门禁。

## 4. 当前工程能力边界

- A5/A6：单排桩一道内支撑冻结剖面的诊断、候选复算及人工工作版选择。
- A3/M3：独立持久化空间/物理参考研究、来源证据、候选计算和独立复核包；不修改主设计，不签发施工图。
- 螺屿村 3-3：已支持原设计报告打印数值提取与五阶段条件性研究；缺少 FRWS 原生节点数组、完整地勘水文和现场边界时，不宣称同条件复现。
- IFC：已改进钢筋圆截面与钢筋笼表达；实际构件几何、连接、配筋及跨软件一致性仍需真实图纸校验。

## 5. 后续工程迭代

下一阶段按 R01.2 推进：
1. 完成 M3 物理参考运行链的独立测试，覆盖 ZIP 输入、哈希、权限、重复请求、租约恢复、候选计算、方法复核与结果导出。
2. 将螺屿村 3-3 原始 PDF 解析结果与上传原件 SHA256 绑定，建立参数逐项来源台账。
3. 取得 DXF/地勘/水文/节点详图后，建立可复算的控制剖面输入。
4. 分别验证坡台压力映射、有限邻载、岩端约束、斜撑双端协调和分阶段地下水。
5. 以上验证完成后再推进统一工程模型和计算内核整合。

任何自动测试通过都不代表工程设计已通过规范校核或获得正式签发。
