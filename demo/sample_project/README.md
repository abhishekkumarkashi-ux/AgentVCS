# AgentVCS sample application

A small FastAPI user service used in AgentVCS demonstrations. Its dependency chain
is `api -> auth/user_service -> database/models`. The app uses an in-memory store so
the example has no external service requirements.

Run its tests from this directory with `python -m pytest -q`.

The demo runner copies this project into a temporary directory before it initializes
Git or edits files. Running the demonstration does not modify this sample.
