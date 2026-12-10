"""Browser regression tests that use local HTML and never call the solver API."""

from urllib.parse import quote

import pytest
from selenium import webdriver
from selenium.common.exceptions import JavascriptException
from selenium.webdriver.chrome.options import Options

from examples.common import fill_response_field


@pytest.fixture
def browser():
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    driver = webdriver.Chrome(options=options)
    try:
        yield driver
    finally:
        driver.quit()


def test_fill_response_field_updates_local_page_and_dispatches_events(browser):
    html = """
    <textarea name="captcha-response"></textarea>
    <script>
      window.receivedEvents = [];
      const field = document.querySelector('[name="captcha-response"]');
      field.addEventListener('input', () => window.receivedEvents.push('input'));
      field.addEventListener('change', () => window.receivedEvents.push('change'));
    </script>
    """
    browser.get(f"data:text/html;charset=utf-8,{quote(html)}")

    fill_response_field(browser, "captcha-response", "local-test-token")

    state = browser.execute_script(
        """
        const field = document.querySelector('[name="captcha-response"]');
        return {value: field.value, events: window.receivedEvents};
        """
    )
    assert state == {
        "value": "local-test-token",
        "events": ["input", "change"],
    }


def test_fill_response_field_fails_when_target_field_is_missing(browser):
    browser.get("data:text/html,<p>Local test page</p>")

    with pytest.raises(JavascriptException, match="Response field missing-field was not found"):
        fill_response_field(browser, "missing-field", "local-test-token")


@pytest.fixture
def friendly_demo():
    """Serve the demo's module-initialization shape without external resources."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    sdk_hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/@friendlycaptcha/"):
                sdk_hits.append(self.path)
                body = b"window.frcWidget = {};"
                content_type = "text/javascript"
            else:
                body = b"""<form id="testForm"><div id="frcMount" class="frc-captcha"></div></form>
                <script type="module">
                import { FriendlyCaptchaSDK } from "/@friendlycaptcha/sdk@0.1/+esm";
                const sdk = new FriendlyCaptchaSDK();
                sdk.createWidget({element: document.getElementById('frcMount'),
                                  sitekey: "LOCAL_SITEKEY"});
                </script>"""
                content_type = "text/html"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/", sdk_hits
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("solver_fails", [False, True])
def test_friendly_v2_main_blocks_sdk_and_delivers_one_proxyless_solution(
    browser, friendly_demo, monkeypatch, capsys, solver_fails
):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from examples.friendly import friendly_captcha_v2 as example

    target_url, sdk_hits = friendly_demo
    tasks = []

    class Solver:
        def solve(self, task):
            tasks.append(task.to_dict())
            if solver_fails:
                raise RuntimeError("Synthetic solver failure")
            return {"token": "LOCAL_TEST_TOKEN"}

    monkeypatch.setenv("FRIENDLY_CAPTCHA_V2_TARGET_URL", target_url)
    monkeypatch.setattr(example, "Driver", lambda **_kwargs: nullcontext(browser))
    monkeypatch.setattr(example, "create_client", lambda: nullcontext(Solver()))
    monkeypatch.setattr(example, "time", SimpleNamespace(sleep=lambda _: None))

    if solver_fails:
        with pytest.raises(RuntimeError, match="Synthetic solver failure"):
            example.main()
    else:
        example.main()

    assert tasks == [
        {
            "type": "FriendlyCaptchaTaskProxyless",
            "websiteURL": target_url,
            "websiteKey": "LOCAL_SITEKEY",
            "version": "v2",
            "moduleScript": target_url + "@friendlycaptcha/sdk@0.1/+esm",
        }
    ]
    assert sdk_hits == []
    values = browser.execute_script(
        "return new FormData(document.querySelector('form')).getAll('frc-captcha-response')"
    )
    assert values == ([] if solver_fails else ["LOCAL_TEST_TOKEN"])
    assert ("token delivered to the form" in capsys.readouterr().out) is not solver_fails


@pytest.mark.parametrize("field_name", ["frc-captcha-response", "custom-v2-response"])
def test_friendly_v2_reuses_the_configured_field_and_dispatches_events(browser, field_name):
    from examples.friendly.friendly_captcha_v2 import APPLY_TOKEN_SCRIPT

    html = f'''<form><div id="frcMount" data-form-field-name="{field_name}"></div>
        <input type="hidden" name="{field_name}" value="old"></form>
        <script>
          window.events = [];
          const field = document.querySelector('input');
          for (const name of ['input', 'change'])
            field.addEventListener(name, () => window.events.push(name));
        </script>'''
    browser.get(f"data:text/html;charset=utf-8,{quote(html)}")
    assert browser.execute_script(APPLY_TOKEN_SCRIPT, "LOCAL_TOKEN") == field_name
    assert browser.execute_script("return window.events") == ["input", "change"]
    assert browser.execute_script(
        "return new FormData(document.querySelector('form')).getAll(arguments[0])", field_name
    ) == ["LOCAL_TOKEN"]


def test_friendly_v2_refuses_an_already_loaded_widget(browser):
    from examples.friendly.friendly_captcha_v2 import APPLY_TOKEN_SCRIPT, EXTRACT_PARAMS_SCRIPT

    html = """<form><div id="frcMount"></div></form><script>window.frcWidget = {};</script>
    <script type="text/plain">new FriendlyCaptchaSDK(); sdk.createWidget({sitekey: 'LOCAL'});</script>"""
    browser.get(f"data:text/html;charset=utf-8,{quote(html)}")
    for script, args in [(EXTRACT_PARAMS_SCRIPT, []), (APPLY_TOKEN_SCRIPT, ["LOCAL_TOKEN"])]:
        with pytest.raises(JavascriptException, match="widget SDK was not blocked"):
            browser.execute_script(script, *args)


@pytest.mark.parametrize("token", ["", None])
def test_friendly_v2_rejects_empty_tokens(browser, token):
    from examples.friendly.friendly_captcha_v2 import APPLY_TOKEN_SCRIPT

    browser.get('data:text/html,<form><div id="frcMount"></div></form>')
    with pytest.raises(JavascriptException, match="empty token"):
        browser.execute_script(APPLY_TOKEN_SCRIPT, token)


def test_friendly_v2_reports_changed_demo_configuration(browser):
    from examples.friendly.friendly_captcha_v2 import EXTRACT_PARAMS_SCRIPT

    html = """<form><div id="frcMount"></div></form>
    <script type="text/plain">new FriendlyCaptchaSDK(); sdk.createWidget({});</script>"""
    browser.get(f"data:text/html;charset=utf-8,{quote(html)}")
    with pytest.raises(JavascriptException, match="v2 configuration could not be extracted"):
        browser.execute_script(EXTRACT_PARAMS_SCRIPT)
