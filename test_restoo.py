"""Pruebas offline: simulan el HTML público observado, sin consultar Restoo."""
import unittest
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright
from bob_monitor import (
    ROME, discover_services, availability_url, extract_slots, goto_checked,
)

BASE = "https://example.test/it/reservar"
ACTION = BASE + "/seleccionar-horario"
DAYS = [(datetime.now(ROME).date() + timedelta(days=i)).isoformat() for i in range(6)]


def fixture_dates():
    labels = []
    for i, day in enumerate(DAYS):
        status, extra = ("1", "") if i < 2 else ("45", "is-closed")
        labels.append(f'<label class="js-date-button {extra}" data-booking-available="{status}"><input name="button_date" value="{day}"></label>')
        if i < 2:
            labels.append(f'<label class="js-service-button" data-booking-available="1"><input name="service" id="service-{day}-1" value="19:30:00"></label>')
    return f'<form action="{ACTION}"><input id="input_pax_adults" value="2">{"".join(labels)}</form>'


def fixture_slots(day):
    return f'''<h2>Scelga un orario.</h2>
      <label class="js-select-datetime is-unavailable" data-booking-available="" data-date="{day}" data-area-id="1"><span class="btn-block__label">19:30 / 22:30</span></label>
      <label class="js-select-datetime" data-booking-available="1" data-date="{day}" data-area-id="5"><span class="btn-block__label">22:30</span></label>'''


class RestooTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import os
        self.p = await async_playwright().start()
        kwargs = {"headless": True}
        if os.getenv("PLAYWRIGHT_EXECUTABLE"):
            kwargs["executable_path"] = os.environ["PLAYWRIGHT_EXECUTABLE"]
        self.browser = await self.p.chromium.launch(**kwargs)
        self.page = await self.browser.new_page()

        async def route(req):
            url = req.request.url
            q = parse_qs(urlsplit(url).query)
            if url == BASE:
                html = fixture_dates()
            elif q.get("pax") == ["8"]:
                html = "<h2>Nessuna disponibilità in Bob Alchimia a Spicchi</h2>"
            else:
                html = fixture_slots(q["date"][0])
            await req.fulfill(status=200, body=html, content_type="text/html")
        await self.page.route("https://example.test/**", route)

    async def asyncTearDown(self):
        await self.browser.close()
        await self.p.stop()

    async def test_services(self):
        await goto_checked(self.page, BASE)
        action, candidates = await discover_services(self.page)
        self.assertEqual(action, ACTION)
        self.assertEqual(candidates, [(DAYS[0], "19:30:00"), (DAYS[1], "19:30:00")])

    async def test_real_slot_not_range(self):
        await goto_checked(self.page, availability_url(ACTION, DAYS[0], "19:30:00", 2))
        self.assertEqual(await extract_slots(self.page, DAYS[0], 2), ["22:30 (zona 5)"])

    async def test_unavailable_group(self):
        await goto_checked(self.page, availability_url(ACTION, DAYS[0], "19:30:00", 8))
        self.assertEqual(await extract_slots(self.page, DAYS[0], 8), [])

    async def test_wrong_date_fails(self):
        await goto_checked(self.page, availability_url(ACTION, DAYS[0], "19:30:00", 2))
        with self.assertRaises(RuntimeError):
            await extract_slots(self.page, DAYS[1], 2)

    async def test_unknown_html_fails(self):
        await goto_checked(self.page, availability_url(ACTION, DAYS[0], "19:30:00", 2))
        await self.page.set_content("<h2>Otra pantalla</h2>")
        with self.assertRaises(RuntimeError):
            await extract_slots(self.page, DAYS[0], 2)


if __name__ == "__main__":
    unittest.main()
