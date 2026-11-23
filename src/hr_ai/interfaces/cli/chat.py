import logging
import uuid

from langgraph.types import Command

from hr_ai.application.graph.main_graph import build_main_graph
from hr_ai.container import build_container

logger = logging.getLogger(__name__)


def main() -> None:
    """Run an interactive local chat using seeded adapters."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    container = build_container()
    graph = build_main_graph(container)
    thread_id = str(uuid.uuid4())
    employee_id = container.auth.authenticate(None)
    logger.info("Local HR-AI chat started. Enter /quit to exit.")
    while True:
        message = input("You: ")
        if message.strip().lower() == "/quit":
            break
        config = {"configurable": {"thread_id": thread_id}}
        result = graph.invoke(
            {"employee_id": employee_id, "message": message, "conversation": []},
            config,
        )
        snapshot = graph.get_state(config)
        interrupts = [item for task in snapshot.tasks for item in task.interrupts]
        if interrupts:
            logger.info("Confirmation required: %s", interrupts[0].value)
            answer = input("Apply this change? [y/N] ")
            result = graph.invoke(
                Command(resume=answer.strip().lower() in {"y", "yes"}),
                config,
            )
        logger.info("HR-AI: %s", result.get("response", ""))


if __name__ == "__main__":
    main()
