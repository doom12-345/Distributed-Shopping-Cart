"""购物车副本服务（主入口）。

这个文件只剩三件事：建 app、挂三组路由、启动前重放日志。
所有业务逻辑都在别的文件里，被老师追问时按这个顺序翻：

  state.py        全局状态：我是谁、数据放哪、锁怎么分、WAL 怎么读写
  faults.py       故障注入开关：延迟 / 抖动 / 重复发 / 丢包 / 卡死 / 时钟偏移
  api_cart.py     加购 / CAS / 读      ← 业务面，最常被问
  api_internal.py 收推送 / 供拉取      ← 副本之间怎么说话
  api_admin.py    健康 / 状态 / 配置 / 清库  ← 实验取证入口
  quorum.py       W/R 判定            ← "写入成功"到底意味着什么
  replica.py      副本通信            ← 超时、转发、归属节点
  vv.py           版本向量比较与合并  ← "为什么不能用物理时钟"
  model.py        数据结构与合并规则
  dedupe.py       msg_id 去重表
  migrate.py      副本迁移（分批搬、断点续传、ready 门槛）  ← 实验 5

启动方式：
  双击 run\\start_all.bat 一次开三个窗口；或 run\\start_n1.bat 单独开一个。
  端口由环境变量 PORT 决定，节点名由 NODE_ID 决定，监听地址由 HOST 决定。
  本地默认 127.0.0.1，容器内需设为 0.0.0.0。
"""

import logging

from flask import Flask

import api_admin
import api_cart
import api_internal
import replica
import state

app = Flask(__name__)
# 关掉 Flask 自带的访问日志：太吵，录屏时会把关键的 vv 变化刷走
logging.getLogger("werkzeug").setLevel(logging.WARNING)

# 三组路由分开注册，对应三个文件。顺序不影响结果，路由路径互不重叠。
app.register_blueprint(api_cart.bp)
app.register_blueprint(api_internal.bp)
app.register_blueprint(api_admin.bp)


if __name__ == "__main__":
    print(f"启动 {state.NODE_ID}  端口 {state.PORT}  quorum {state.CONFIG}")
    print(f"副本列表 {replica.ALL_NODES}")
    print(f"日志文件 {state.WAL_PATH}")
    # 先把磁盘日志重放回内存，再对外提供服务。
    # 顺序反了会出现"服务已经在接请求，但数据还没恢复完"的窗口。
    state.load_wal()
    app.run(host=state.HOST, port=state.PORT, threaded=True, use_reloader=False)
