# devices_reboot_test

通过 Windows 串口执行多设备重启稳定性测试，生成 Excel、文本和 HTML 报告。

## 准备

1. 安装依赖：`pip install -r requirements.txt`。
2. 将 `config/devices.example.py` 复制为 `config/devices.py`，填写设备端口、序列号及所需授权信息。`config/devices.py` 不会提交到 Git；请勿将真实设备凭据写入示例文件。
3. 按需调整 `config/prod.py` 中的测试次数、超时设置和报告文案。原 `config/settings.py`、`config/report_config.py` 保留为兼容导入入口，今后统一修改 `config/prod.py`。

更换设备类型时，在 `config/prod.py` 中设置该设备实际输出的 `SUCCESS_KEYWORD`；若只需一个关键词，将 `SUCCESS_KEYWORD2` 设为 `None`。以发送 `reboot` 到收到配置的启动关键词计时：默认 60 秒内为正常启动，超过 60 秒记为慢启动，等待 120 秒仍未检测到则自动补发 `reboot`，最多补发 3 次。

只有首次等待内检测到启动关键词才记为 PASS。首次超时后即使补发 `reboot` 恢复，也记为 FAIL；Excel 的失败原因和超时重启次数会保留恢复事实，成功率按 PASS / (PASS + FAIL) 计算。

本地使用仍可运行 `python main.py`，按 Enter 确认后执行真机测试；此入口保留原有交互流程，不受平台的 `CHECK_ONLY` 开关控制。新生成的报告和日志统一保存在 `artifacts/run_<时间>_<随机后缀>/`，不会提交到 Git。原 `设备测试结果报告/` 中的历史结果保留原位。

## 平台接入

平台中填写变量文件路径 `config/prod.py`、脚本路径 `tools/run.py`。支持从任意工作目录执行：

```powershell
pip install -r requirements.txt
python tools/run.py
```

默认 `CHECK_ONLY = True`：校验配置并输出 `CHECK_ONLY` 状态，即使尚无本机设备文件也能运行；不打开串口，不将配置检查当作真机测试通过。要执行实际测试，先在执行机准备好本机 `config/devices.py`，选择设备，再在平台覆盖 `CHECK_ONLY = False`。实际测试沿用当前每台 500 轮的配置，可通过 `REBOOT_COUNT` 调整。

设备选择规则：

- `DEVICE_LIST = ["SN_DEMO_001"]` 按 SN 筛选，顺序与列表一致。
- `DEVICE_INFO = {"sn": "SN_DEMO_001", "port": "COM1", "baudrate": 115200}` 可补充设备信息；也可使用多个设备字典组成的列表。按 `sn` 与本机清单合并，授权字段只从本机文件读取。
- 两者都有值时，`DEVICE_LIST` 决定最终设备；只有 `DEVICE_INFO` 有值时，使用其中的设备；两者都为空时使用全部本机设备。未找到的 SN、重复 SN/端口、缺少必要字段均会失败，不会偷偷改测其他设备。
- `user_id`、`license_id` 保存在被 Git 忽略的 `config/devices.py` 中，不填入平台变量或仓库。

每次执行创建独立批次，避免覆盖历史结果：

```text
artifacts/run_<时间>_<随机后缀>/
├── console.log             # 控制台实时日志的 UTF-8 副本
├── result.json             # 状态、退出码、失败原因和本批次明细
├── 汇总报告_<时间>.txt       # 真机测试时生成
├── 测试报告_<时间>.html      # 真机测试时生成；中断时标记“已中断”
└── SN_<SN>_<时间>/          # 每台设备的 Excel、摘要与串口日志
```

平台入口退出码：`0` 为配置检查完成或全部计划测试通过（以 `result.json` 的状态区分），`1` 为配置错误、FAIL、ERROR、轮次不足或报告生成失败，`130` 为用户中断。中断会等待线程关闭串口，保留已完成部分的报告。

本次适配没有新增第三方依赖，继续使用 `requirements.txt` 中已固定版本的 `pandas==2.3.3`、`openpyxl==3.1.5`、`pyserial==3.5`。配置、批次归档和模拟测试使用标准库。

若需重新生成交付 Word 文档，先运行 `pip install -r tools/requirements-docs.txt`，再运行 `python tools/build_delivery_docs.py`。

基础语法检查：`python -m compileall -q .`。真机串口测试仅在设备和端口已确认时执行。

平台回归测试：`python -m unittest discover -s tests -v`。测试在临时副本运行，使用模拟串口，不读取本机真实设备配置；覆盖默认检查、设备选择、首次超时补发后仍判 FAIL、串口错误、报告写入失败和中断产物保留。

## 版本迭代

- 每次迭代从 `main` 建立分支并提交 PR，确认后再合并到 `main`。
- 发布版本使用 `v主版本.次版本.修订号` 标签；当前基线版本为 `v2.0.0`。
- 每次发布前更新 [CHANGELOG.md](CHANGELOG.md)，写明用户可见的变化、修复和兼容性影响。
- 提交和拉取请求会在 Windows 上运行 Python 3.13 语法检查，并用示例设备配置检查模块导入；这些检查不代替真机测试。
- 发布前核对提交内容，不将 `config/devices.py`、测试结果或历史备份加入仓库。
