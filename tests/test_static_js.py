"""Front-end helpers, run under Node (skipped when Node is not installed).

The static pages have no build step, so the scripts are evaluated in a bare `vm` context with just enough
browser stubs for the functions under test.
"""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
NODE = shutil.which("node")

PRELUDE = """
const fs = require('fs'), vm = require('vm'), path = require('path');
const load = (name, sandbox) => {
    const ctx = vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync(path.join(process.env.STATIC_DIR, name), 'utf8'), ctx, { filename: name });
    return ctx;
};
const run = (ctx, code) => vm.runInContext(code, ctx);
"""


def run_node(body, tz="UTC"):
    """Run `body` (async JS, ends with `return value`) in Node and return the JSON-decoded result."""
    script = PRELUDE + "(async () => {\n" + body + "\n})().then(r => console.log(JSON.stringify(r)));\n"
    env = {**os.environ, "TZ": tz, "STATIC_DIR": str(STATIC)}
    proc = subprocess.run([NODE, "-"], input=script, env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    if proc.returncode != 0:
        raise AssertionError(f"node failed:\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


PORTAL_SANDBOX = """
const store = { token: 'expired-token', user: JSON.stringify({ id: 1, role: 'client' }) };
const sandbox = {
    localStorage: {
        getItem: k => (k in store ? store[k] : null),
        setItem: (k, v) => { store[k] = String(v); },
        removeItem: k => { delete store[k]; },
    },
    location: { origin: 'https://help.example.com', pathname: '/dashboard', search: '', href: '' },
    fetch: async () => ({ status: 401, ok: false, json: async () => ({ detail: 'Could not validate credentials' }) }),
    FormData: class {}, URL, URLSearchParams, document: {}, console,
};
const portal = load('portal.js', sandbox);
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class PortalScriptTests(unittest.TestCase):
    def test_safe_next_only_returns_paths_on_this_site(self):
        # ?next= feeds location.href after login. The browser drops tabs/newlines and treats "\" like "/",
        # so "/\evil.com" and "/<tab>/evil.com" are really "//evil.com": an open redirect.
        cases = ["/dashboard", "/painel#ticket-5", "/acompanhar?codigo=ABC123", "/",
                 "//evil.com", "/\\evil.com", "/\t/evil.com", "/\n/evil.com", "/\\/evil.com",
                 "https://evil.com", "evil.com", "javascript:alert(1)", "", None]
        out = run_node(PORTAL_SANDBOX + f"""
            return {json.dumps(cases)}.map(c => run(portal, 'Portal.safeNext(' + JSON.stringify(c) + ')'));
        """)
        self.assertEqual(out[:4], ["/dashboard", "/painel#ticket-5", "/acompanhar?codigo=ABC123", "/"])
        self.assertEqual(out[4:], [None] * (len(cases) - 4))

    def test_expired_session_is_cleared_before_going_to_the_login_page(self):
        # With the stale token/user kept, the login page ("already logged in") sent the user straight back to
        # the page that had just answered 401: an endless redirect loop.
        out = run_node(PORTAL_SANDBOX + """
            let message = null;
            try { await run(portal, "Portal.api('/auth/me')"); } catch (e) { message = e.message; }
            return { message, token: store.token ?? null, user: store.user ?? null, href: sandbox.location.href };
        """)
        self.assertIn("expirou", out["message"])
        self.assertIsNone(out["token"])
        self.assertIsNone(out["user"])
        self.assertEqual(out["href"], "/?next=%2Fdashboard")

    REQUIRE_AUTH = """
        sandbox.fetch = async () => ({ status: %d, ok: false, json: async () => ({ detail: %s }) });
        let settled = 'pending';
        run(portal, 'Portal.requireAuth()').then(() => { settled = 'resolved'; }, () => { settled = 'rejected'; });
        await new Promise(resolve => setTimeout(resolve, 50));
        return { settled, token: store.token ?? null, href: sandbox.location.href };
    """

    def test_deactivated_account_goes_back_to_the_login_page(self):
        # /auth/me answers 400 "Inactive user" when the account was deactivated but the browser still holds a
        # valid token. The page used to stay half loaded, without even a "Sair" button.
        out = run_node(PORTAL_SANDBOX + self.REQUIRE_AUTH % (400, "'Inactive user'"))
        self.assertEqual(out, {"settled": "pending", "token": None, "href": "/?next=%2Fdashboard"})

    def test_server_error_keeps_the_session(self):
        out = run_node(PORTAL_SANDBOX + self.REQUIRE_AUTH % (500, "'boom'"))
        self.assertEqual(out["settled"], "rejected")
        self.assertEqual(out["token"], "expired-token")
        self.assertEqual(out["href"], "")


@unittest.skipUnless(NODE, "Node.js is not installed")
class AdminPanelScriptTests(unittest.TestCase):
    APP_SANDBOX = """
        const classList = { add() {}, remove() {}, toggle() {} };
        const element = () => ({ addEventListener() {}, classList, dataset: {} });
        const sandbox = {
            document: { getElementById: element, querySelectorAll: () => [], addEventListener() {} },
            localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
            window: { location: { hash: '' } }, console, Intl, Date,
        };
        const app = load('app.js', sandbox);
        // Same shape as the API: UTC, no "Z"
        const naive = ms => new Date(Date.now() + ms).toISOString().slice(0, -1);
    """

    def test_api_datetimes_are_read_as_utc(self):
        # In Sao Paulo (UTC-3) "2026-12-20T02:51:00" is 23:51 on the 19th. The panel used to show 02:51 on the 20th.
        out = run_node(self.APP_SANDBOX + """
            return {
                zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
                naive: run(app, 'formatDate("2026-12-20T02:51:00")'),
                explicitUtc: run(app, 'formatDate("2026-12-20T02:51:00Z")'),
                dayNaive: run(app, 'formatDateOnly("2026-12-20T02:51:00")'),
                dayUtc: run(app, 'formatDateOnly("2026-12-20T02:51:00Z")'),
            };
        """, tz="America/Sao_Paulo")
        if out["zone"] != "America/Sao_Paulo":
            self.skipTest("could not switch the time zone of the Node process")
        self.assertEqual(out["naive"], out["explicitUtc"])
        self.assertIn("Dec 19, 2026", out["naive"])
        self.assertEqual(out["dayNaive"], out["dayUtc"])
        self.assertEqual(out["dayNaive"], "12/19/2026")

    def test_overdue_check_does_not_depend_on_the_browser_time_zone(self):
        for tz in ("America/Sao_Paulo", "Asia/Tokyo", "UTC"):
            out = run_node(self.APP_SANDBOX + """
                const check = (ms, status = 'open') =>
                    run(app, 'isOverdue(' + JSON.stringify({ sla_due_at: naive(ms), status }) + ')');
                return { past: check(-3600e3), future: check(3600e3), closed: check(-3600e3, 'closed') };
            """, tz=tz)
            self.assertEqual(out, {"past": True, "future": False, "closed": False}, tz)


if __name__ == "__main__":
    unittest.main()
