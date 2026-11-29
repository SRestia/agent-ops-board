# agent-ops-board（多 AI 运维面板）

给同时跑很多 AI 代理和后台任务的人用的本机运维面板：采集器每 5 秒检查一遍所有代理、任务和常驻脚本；任务面板可拖拽排期、
每次改动都有记录；定时自检；AI 会话记录增量备份，并能校验后完整还原。

![演示面板 Agents 页](docs/screenshot.png)

![演示面板 Tasks 页](docs/screenshot-tasks.png)

*图中是 `scripts/init_demo.py` 生成的假数据。*

## 功能

- **采集器** `board/status_board.py`：每 5 秒汇总登记表里的窗口 / 子代理 / 后台任务（按上级嵌套、任务号随上级继承）、
  任务启动日志（结尾有 `exit=.. ok=..` 算结束）、常驻脚本（可选 psutil）、自检心跳和任务概况。超过预计时长 1.5 倍"需注意"、
  3 倍"故障"；日志 15 / 45 分钟没动静算需注意 / 故障；每项记"上次健康"的时间。输出 `live.json` / `live.js`。
- **本机页面**（只开在 127.0.0.1）：Agents 页（警报、计数、代理树）和 Tasks 页（四列排期，拖卡片改排期、下拉改状态）。
  写接口只接受面板页面自己发来的"挪动 / 改状态"（校验 Host 和 Origin），端口被占用时拒绝共用。
- **任务面板** `board/task_board.py`：`tasks.json` 是唯一正本，每改一个字段往 `changes.jsonl` 追加一行（谁、何时、从什么到什么），
  每个读者有自己的游标。人说了算的规则：AI 定紧急度 / 重要度要附理由，不能改人定的档；AI 新加的大事项进收件箱，等人拖出来才算批准。
- **自检** `board/agent_status.py`：文字快照，退出码 0 / 1 / 2 表示正常 / 需注意 / 故障；写心跳；`live.json` 停更就报采集器挂了。
  附 PowerShell 脚本注册成每 20 分钟一次的计划任务。
- **会话记录备份** `board/backup.py`：增量复制（路径 + 大小 + 修改时间，只改了时间的逐字节比），每份带清单；还原时顺着链重建任一天，
  逐个核对大小；从不删改源文件和旧备份。

## 怎么跑

```bash
python scripts/init_demo.py          # 在 ./var 生成中性的假数据
python board/status_board.py         # 打开 http://127.0.0.1:8787/
python -m unittest discover -s tests -v
```

**平台**：Windows 11 上开发和使用（Windows 优先），Linux / macOS 没测过。

## 我的角色

我为自己的多 AI 协作流程设计了这个面板，拆分任务，由 AI 编码代理实现，我逐项验收。公开版是从私有项目里抽出的通用部分：
去掉了内部面板的数据、措辞和项目专用规则，网页重写成一个简洁的中性页面，并用假数据单独重新测试。

## 许可

MIT，见 [LICENSE](LICENSE)。
