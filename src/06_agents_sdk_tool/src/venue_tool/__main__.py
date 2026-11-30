"""运行一次会议室查询示例。"""

from agents import Runner

from . import agent

if __name__ == "__main__":
    result = Runner.run_sync(agent, "A201 能坐 100 人吗？现在可用吗？")
    print(result.final_output)
