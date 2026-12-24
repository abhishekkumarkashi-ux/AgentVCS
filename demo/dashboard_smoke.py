"""Optional local smoke test. Requires Playwright with Chromium."""

import os
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ProjectCreate


def main():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock, sync_playwright() as pw:
        app = create_app(str(Path(tmp) / "preview.db"))
        core = app.state.service
        user, token = core.create_human("Reviewer", is_admin=True)
        project = core.create_project(ProjectCreate(name="Example"), user["id"])
        agent = core.register_agent(
            AgentCreate(project_id=project.id, tool="custom", label="api-agent"), user["id"]
        )
        core.add_protected_path(project.id, "db/")
        checkout = Path(tmp) / project.id
        checkout.mkdir()
        os.environ["AGENTVCS_REPOSITORIES_ROOT"] = tmp

        def git(*args):
            subprocess.run(
                ["git", "-c", "user.name=Reviewer", "-c", "user.email=test@example.org",
                 "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={os.devnull}", *args],
                cwd=checkout, check=True, capture_output=True,
            )

        git("init", "-b", "main")
        (checkout / "app.py").write_text("import api", encoding="utf-8")
        (checkout / "api.py").write_text("version = 1", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "initial")
        git("branch", "feature")
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            browser = pw.chromium.launch(executable_path=os.environ.get("CHROME_PATH"))
            page = browser.new_page(viewport={"width": 1360, "height": 840})
            page.set_default_timeout(9000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("response", lambda r: print(r.status, r.url) if r.status >= 400 else None)
            page.goto(f"http://127.0.0.1:{sock.getsockname()[1]}/dashboard")
            if os.getenv("AVCS_PREVIEW"):
                page.screenshot(path=os.environ["AVCS_PREVIEW"])
            page.fill("#token", token)
            page.click("#browse-projects-button")
            page.click("#project-list button")
            for label in ["Overview", "Dependencies", "Merge forecast", "Task plans", "Activity"]:
                page.get_by_role("link", name=label, exact=True).click()
                page.wait_for_selector("#workspace")
                page.wait_for_selector(".connected")
                assert token not in page.content()
                if label == "Overview":
                    core.claim(
                        ClaimCreate(project_id=project.id, agent_id=agent.id,
                                    intent="Add index", paths=["db/schema.sql"]),
                        user["id"],
                    )
                    page.wait_for_selector("#claims button")
                    page.fill("#claim-search", "api-agent")
                    page.once("dialog", lambda dialog: dialog.accept())
                    page.click("#claims button")
                    expect(page.locator("#claim-count")).to_have_text("1")
                    if os.getenv("AVCS_PREVIEW"):
                        page.screenshot(path=os.environ["AVCS_PREVIEW"] + ".board.png", full_page=True)
                elif label == "Dependencies":
                    page.click("#analyze-button")
                    page.wait_for_selector("#graph svg")
                elif label == "Merge forecast":
                    page.fill("#forecast-source", "feature")
                    page.click("#forecast-form button")
                    page.wait_for_selector("#forecast-matrix table")
                    page.get_by_role("button", name="Check", exact=True).click()
                    assert page.input_value("#forecast-source") == "main"
                    assert page.input_value("#forecast-target") == "feature"
                elif label == "Task plans":
                    page.fill("#orch-goal-input", "Add an API route and test it")
                    page.click("#orch-plan-form button")
                    page.wait_for_selector("#orchestration-approvals button")
                elif label == "Activity":
                    page.focus("#scrubber")
                    page.keyboard.press("Home")
                    assert page.input_value("#replay-event-id")
                    page.click("#replay-form button")
                    expect(page.locator("#replay-results")).to_contain_text("historical")
                for width in (390, 1360):
                    page.set_viewport_size({"width": width, "height": 840})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (label, width)
                print(label, "OK")
            page.fill("#event-search", "nothing matches")
            assert "No events" in page.locator("#events").inner_text()
            page.click("#sign-out-button")
            page.wait_for_selector("#token")
            assert not errors, errors
            browser.close()
            print("Sign-out OK")
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    main()
