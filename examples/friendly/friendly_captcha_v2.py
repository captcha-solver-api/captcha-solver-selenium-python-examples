"""Solve Friendly Captcha v2 on its official demo without a customer proxy.

What it does:
    Opens the official demo with the widget SDK blocked, reads its programmatic site key,
    solves FriendlyCaptchaTaskProxyless with version="v2", and puts the token into the form.
    Confirms that FormData contains the token; the demo has no server-side verification flow.

To use another page, adapt the SDK URL blocking, configuration extraction, form, callbacks,
submission and acceptance check to that page. Do not treat the demo's simulated success UI
as proof of token validity. The v2 response field is ``frc-captcha-response``.

How it works:
    STEP-01 - Read the target URL and start the browser/client.
    STEP-02 - Block the widget SDK before opening the demo.
    STEP-03 - Extract the site key from the demo's v2 configuration.
    STEP-04 - Solve one proxyless Friendly Captcha v2 task through the SDK.
    STEP-05 - Put the returned token into the demo form's v2 response field.
    STEP-06 - Confirm that the token is included in the form data.
"""

import sys
import time
from pathlib import Path

from captcha_solver_api.tasks import FriendlyCaptchaTaskProxyless
from selenium.webdriver.support.ui import WebDriverWait
from seleniumbase import Driver

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from examples.common import create_client, logged_example, required_env  # noqa: E402

# The official demo imports @friendlycaptcha/sdk from a CDN, including through WP Rocket.
BLOCKED_SDK_URLS = ["*://*/@friendlycaptcha/sdk*"]

EXTRACT_PARAMS_SCRIPT = r"""
const mount = document.querySelector('#frcMount');
const config = [...document.scripts].find(script =>
  script.textContent.includes('new FriendlyCaptchaSDK') &&
  script.textContent.includes('createWidget')
);
if (!mount || !config) return null;
if (!mount.closest('form')) throw new Error('The Friendly Captcha demo form is missing');
if (window.frcWidget) throw new Error('The Friendly Captcha widget SDK was not blocked');
const sitekey = config.textContent.match(/\bsitekey\s*:\s*["']([^"']+)["']/)?.[1];
if (!sitekey) throw new Error('The demo v2 configuration could not be extracted');
return {websiteURL: location.href, websiteKey: sitekey};
"""

APPLY_TOKEN_SCRIPT = r"""
const token = arguments[0];
if (typeof token !== 'string' || !token) throw new Error('The SDK returned an empty token');
const mount = document.querySelector('#frcMount');
const form = mount?.closest('form');
if (!form) throw new Error('The Friendly Captcha demo form is missing');
if (window.frcWidget) throw new Error('The Friendly Captcha widget SDK was not blocked');
const name = mount.getAttribute('data-form-field-name') || 'frc-captcha-response';
let field = [...form.querySelectorAll('input, textarea')].find(field => field.name === name);
if (!field) {
  // Blocking the SDK also prevents it from creating its usual hidden input.
  field = document.createElement('input');
  field.type = 'hidden';
  field.name = name;
  form.appendChild(field);
}
field.value = token;
field.dispatchEvent(new Event('input', {bubbles: true}));
field.dispatchEvent(new Event('change', {bubbles: true}));
return name;
"""


@logged_example
def main() -> None:
    # STEP-01: Read the target URL and start the browser/client.
    target_url = required_env("FRIENDLY_CAPTCHA_V2_TARGET_URL")
    with Driver(browser="chrome", headless=False) as driver, create_client() as client:
        # STEP-02: Block the widget SDK before opening the demo.
        driver.execute_cdp_cmd("Network.enable", {})
        driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": BLOCKED_SDK_URLS})
        driver.get(target_url)

        # STEP-03: Extract the site key from the demo's v2 configuration.
        params = WebDriverWait(driver, 30).until(
            lambda browser: browser.execute_script(EXTRACT_PARAMS_SCRIPT)
        )
        print(f"Sitekey received: {params['websiteKey']}")

        # STEP-04: Solve one proxyless Friendly Captcha v2 task through the SDK.
        solution = client.solve(
            FriendlyCaptchaTaskProxyless(
                websiteURL=params["websiteURL"],
                websiteKey=params["websiteKey"],
                version="v2",
            )
        )

        # STEP-05: Put the returned token into the demo form's v2 response field.
        # Token delivery and any subsequent submission are specific to the target page.
        field_name = driver.execute_script(APPLY_TOKEN_SCRIPT, solution["token"])

        # STEP-06: Confirm that the token is included in the form data.
        # The demo cancels form submission and has no server-side token verification.
        # Its simulated success UI does not prove that the supplied token is valid.
        # This checks form delivery only. A real integration must validate the token via
        # siteverify using the website owner's Friendly Captcha API key and check the result.
        delivered = driver.execute_script(
            """
            const form = document.querySelector('#frcMount')?.closest('form');
            if (!form) return false;
            const values = new FormData(form).getAll(arguments[0]);
            return values.length === 1 && values[0] === arguments[1];
            """,
            field_name,
            solution["token"],
        )
        if not delivered:
            raise RuntimeError("The Friendly Captcha v2 token is missing from the form data")
        print("Friendly Captcha v2 token delivered to the form; server acceptance is not checked")
        time.sleep(5)


if __name__ == "__main__":
    main()
