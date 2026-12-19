import os
from dotenv import load_dotenv
from langsmith import Client, traceable
from langsmith.utils import tracing_is_enabled

load_dotenv(override=True)

print("Tracing:", os.getenv("LANGSMITH_TRACING"))
print("Project:", os.getenv("LANGSMITH_PROJECT"))
print("Endpoint:", os.getenv("LANGSMITH_ENDPOINT"))
print("API key loaded:", bool(os.getenv("LANGSMITH_API_KEY")))

if not tracing_is_enabled():
    raise RuntimeError("LangSmith tracing is disabled; set LANGSMITH_TRACING=true.")

client = Client()


@traceable(name="langsmith_test_trace", client=client)
def create_test_trace() -> str:
    return "LangSmith trace test"


try:
    projects = list(client.list_projects(limit=5))
    print("LangSmith connection successful!")

    for project in projects:
        print(project.name)

    create_test_trace()
    client.flush()
    print(f"Trace sent to project: {os.getenv('LANGSMITH_PROJECT')}")

except Exception as exc:
    print("LangSmith check failed:", exc)
    raise