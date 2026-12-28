"""Pruebas unitarias sin navegador ni red."""
import unittest
from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timedelta
from bob_monitor import (
    ROME, discover_services, availability_url, extract_slots,
    DATE_SELECTOR, SLOT_SELECTOR,
)

BASE = "https://example.test/it/reservar"
ACTION = BASE + "/seleccionar-horario"
DAYS = [(datetime.now(ROME).date() + timedelta(days=i)).isoformat() for i in range(6)]


def fake_page(url, payload, headings=()):
    page = MagicMock(url=url)
    def locator(selector):
        item = MagicMock()
        if selector == "h2":
            item.all_text_contents = AsyncMock(return_value=list(headings))
        elif selector == "form":
            item.filter.return_value.evaluate = AsyncMock(return_value=ACTION)
        elif selector == "#input_pax_adults":
            item.wait_for = AsyncMock()
        else:
            item.evaluate_all = AsyncMock(return_value=payload[selector])
        return item
    page.locator.side_effect = locator
    return page


class UnitTests(unittest.IsolatedAsyncioTestCase):
    async def test_candidates(self):
        rows = [{"date": date, "status": "1" if i < 2 else "45", "blocked": i >= 2}
                for i, date in enumerate(DAYS)]
        services = [{"id": f"service-{day}-1", "time": "19:30:00", "status": "1", "blocked": False}
                    for day in DAYS[:2]]
        page = fake_page(BASE, {DATE_SELECTOR: rows, "label.js-service-button": services})
        action, candidates = await discover_services(page)
        self.assertEqual(action, ACTION)
        self.assertEqual(candidates, [(day, "19:30:00") for day in DAYS[:2]])

    async def test_incomplete_calendar_is_error(self):
        with self.assertRaises(RuntimeError):
            await discover_services(fake_page(BASE, {DATE_SELECTOR: []}))

    async def test_slot_and_unavailable_range(self):
        day = DAYS[0]
        rows = [
            {"day": day, "available": "", "blocked": True, "time": "19:30 / 22:30", "area": "1"},
            {"day": day, "available": "1", "blocked": False, "time": "22:30", "area": "5"},
        ]
        page = fake_page(availability_url(ACTION, day, "19:30:00", 2),
                         {SLOT_SELECTOR: rows}, ["Scelga un orario."])
        self.assertEqual(await extract_slots(page, day, 2), ["22:30 (zona 5)"])

    async def test_no_availability(self):
        day = DAYS[0]
        page = fake_page(availability_url(ACTION, day, "19:30:00", 8),
                         {}, ["Nessuna disponibilità in Bob Alchimia a Spicchi"])
        self.assertEqual(await extract_slots(page, day, 8), [])

    async def test_unrecognized_page_is_error(self):
        day = DAYS[0]
        page = fake_page(availability_url(ACTION, day, "19:30:00", 2), {}, ["Otra pantalla"])
        with self.assertRaises(RuntimeError):
            await extract_slots(page, day, 2)

    async def test_wrong_party_is_error(self):
        day = DAYS[0]
        page = fake_page(availability_url(ACTION, day, "19:30:00", 2), {}, ["Scelga un orario."])
        with self.assertRaises(RuntimeError):
            await extract_slots(page, day, 8)


if __name__ == "__main__":
    unittest.main()
