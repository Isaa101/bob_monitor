#!/usr/bin/env python3
"""
BOB Alchimia a Spicchi - monitor de disponibilidad.

Versión preparada para:
- ejecución local con Playwright;
- GitHub Actions usando el Google Chrome ya instalado en el runner.

Comprueba 1..8 personas y envía avisos por ntfy.
No realiza reservas ni rellena datos personales.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import urllib.request
from urllib.parse import urlencode, urlsplit, parse_qs
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.async_api import async_playwright

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "state.json"
DEBUG_HTML = BASE_DIR / "bob_debug.html"
DEBUG_PNG = BASE_DIR / "bob_debug.png"

ROME = ZoneInfo("Europe/Rome")


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise SystemExit(f"No encuentro {CONFIG_PATH.name}")

    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    data.setdefault("url", "https://bobalchimiaspicchi.myrestoo.net/it/reservar")
    data.setdefault("party_sizes", list(range(1, 9)))
    data.setdefault("headless", True)
    data.setdefault("request_delay_seconds", 1.5)
    data.setdefault("timezone", "Europe/Rome")
    data.setdefault("notify_on_first_run", True)
    data.setdefault("notification", {"type": "ntfy", "server": "https://ntfy.sh"})

    # En GitHub se usa un Secret para no publicar el topic.
    topic_from_env = os.environ.get("NTFY_TOPIC", "").strip()
    if topic_from_env:
        data["notification"]["topic"] = topic_from_env

    return data


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {"active": [], "initialized": False}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"active": [], "initialized": False}


def save_state(active: set[str]) -> None:
    STATE_PATH.write_text(
        json.dumps(
            {
                "active": sorted(active),
                "initialized": True,
                "updated_at": datetime.now(ROME).isoformat(),
            },
            indent=2,
            ensure_ascii=False,
        ) + "\n",
        encoding="utf-8",
    )


def post_text(url: str, body: str, headers: dict | None = None) -> None:
    h = {"Content-Type": "text/plain; charset=utf-8"}
    if headers:
        h.update(headers)

    req = urllib.request.Request(
        url,
        data=body.encode("utf-8"),
        headers=h,
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def notify(config: dict, title: str, message: str) -> None:
    n = config.get("notification", {})
    topic = str(n.get("topic", "")).strip()
    server = str(n.get("server", "https://ntfy.sh")).rstrip("/")

    if not topic:
        raise RuntimeError(
            "Falta NTFY_TOPIC. En GitHub debes crearlo como Repository Secret."
        )

    post_text(
        f"{server}/{topic}",
        message,
        {
            # Mantener ASCII en las cabeceras HTTP para compatibilidad.
            "Title": title,
            "Priority": "high",
            "Tags": "pizza,calendar",
            "Click": config["url"],
        },
    )


async def save_debug(page) -> None:
    try:
        DEBUG_HTML.write_text(await page.content(), encoding="utf-8")
    except Exception:
        pass

    try:
        await page.screenshot(path=str(DEBUG_PNG), full_page=True)
    except Exception:
        pass


# Restoo: el calendario indica si el servicio puede consultarse, no si
# tiene plazas para el grupo. Solo se confirma mirando la pantalla de horarios.
DATE_SELECTOR = 'label.js-date-button[data-booking-available]'
SLOT_SELECTOR = 'label.js-select-datetime[data-booking-available]'
NO_AVAILABILITY = "Nessuna disponibilità"


async def goto_checked(page, url: str) -> None:
    response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    if response is None or not response.ok:
        status = response.status if response else "sin respuesta"
        raise RuntimeError(f"Restoo devolvió HTTP {status}; no se actualiza el estado.")


async def discover_services(page) -> tuple[str, list[tuple[str, str]]]:
    """Lee el formulario público y su lista de servicios de los seis días."""
    await page.locator('#input_pax_adults').wait_for(state="visible", timeout=15000)
    rows = await page.locator(DATE_SELECTOR).evaluate_all(
        """els => els.map(el => ({
            date: el.querySelector('input[name="button_date"]')?.value,
            status: el.getAttribute('data-booking-available'),
            blocked: el.classList.contains('is-closed') || el.classList.contains('is-unavailable')
        }))"""
    )
    # La web anuncia una ventana de hoy a hoy+5. Si faltan días,
    # no confundimos un cambio de HTML con falta de mesas.
    today = datetime.now(ROME).date()
    expected = {(today + timedelta(days=i)).isoformat() for i in range(6)}
    if not rows or {row["date"] for row in rows} != expected:
        raise RuntimeError("Calendario Restoo inesperado: no aparecen los seis días previstos.")

    action = await page.locator('form').filter(
        has=page.locator('#input_pax_adults')
    ).evaluate("form => form.action")
    if urlsplit(action).netloc != urlsplit(page.url).netloc or not urlsplit(action).path.endswith('/seleccionar-horario'):
        raise RuntimeError("Ha cambiado la dirección del formulario de horarios.")

    services = await page.locator('label.js-service-button').evaluate_all(
        """els => els.map(el => ({
            id: el.querySelector('input[name="service"]')?.id,
            time: el.querySelector('input[name="service"]')?.value,
            status: el.getAttribute('data-booking-available'),
            blocked: el.classList.contains('is-closed') || el.classList.contains('is-unavailable')
        }))"""
    )
    candidates = []
    for row in rows:
        day = row["date"]
        if row["blocked"]:
            continue
        if row["status"] != "1":
            raise RuntimeError(f"Estado de fecha desconocido en {day}: {row['status']}")
        matches = [service for service in services if
                   (service["id"] or "").startswith(f"service-{day}-")]
        if not matches:
            raise RuntimeError(f"No encuentro los servicios de {day}; comprueba el formulario.")
        for service in matches:
            if service["blocked"]:
                continue
            if service["status"] != "1" or not service["time"]:
                raise RuntimeError(f"Servicio inesperado en {day}: {service}")
            candidates.append((day, service["time"]))
    return action, sorted(set(candidates))


def availability_url(action: str, day: str, time: str, adults: int) -> str:
    """GET del mismo formulario que se envía al pulsar Continuare."""
    params = {
        "update_booking_id": "", "status_id": "1",
        "pax": adults, "pax_children": 0, "date": day, "time": time,
        "experience_id": "", "experience_tickets": "", "area_id": "",
        "input_pax_adults": adults, "input_pax_children": 0,
        "button_date": day, "booking-date": "", "booking-date_submit": "",
    }
    return action + "?" + urlencode(params)


async def extract_slots(page, day: str, adults: int) -> list[str]:
    """Distingue horarios reales de los bloques de horas no disponibles."""
    query = parse_qs(urlsplit(page.url).query)
    if query.get("date") != [day] or query.get("pax") != [str(adults)]:
        raise RuntimeError("Restoo no devolvió la fecha y grupo solicitados.")
    # La respuesta sin plazas muestra un encabezado específico.
    headings = await page.locator("h2").all_text_contents()
    if any(NO_AVAILABILITY.casefold() in h.casefold() for h in headings):
        return []
    if not any("scelga un orario" in h.casefold() for h in headings):
        raise RuntimeError("No se reconoce la página de horarios de Restoo.")

    rows = await page.locator(SLOT_SELECTOR).evaluate_all(
        """els => els.map(el => ({
            day: el.getAttribute('data-date'),
            available: el.getAttribute('data-booking-available'),
            blocked: el.classList.contains('is-unavailable') || el.classList.contains('is-closed'),
            time: el.querySelector('.btn-block__label')?.textContent?.trim(),
            area: el.getAttribute('data-area-id')
        }))"""
    )
    if not rows:
        raise RuntimeError("No aparecen opciones de horario; no se puede afirmar que esté lleno.")
    slots = []
    for row in rows:
        if row["day"] != day:
            raise RuntimeError("Restoo devolvió horarios de una fecha distinta.")
        if row["blocked"]:
            continue
        if row["available"] != "1" or not row["time"]:
            raise RuntimeError(f"Estado de horario inesperado: {row}")
        slots.append(f"{row['time']} (zona {row['area']})")
    return sorted(set(slots))


async def scan_page(page, config: dict) -> dict[int, set[str]]:
    await goto_checked(page, config["url"])
    action, candidates = await discover_services(page)
    result = {}
    delay = max(1.0, float(config.get("request_delay_seconds", 1.5)))
    for size in config["party_sizes"]:
        if not isinstance(size, int) or not 1 <= size <= 8:
            raise RuntimeError("party_sizes debe contener números enteros del 1 al 8.")
        dates = set()
        for day, service_time in candidates:
            await asyncio.sleep(delay)
            await goto_checked(page, availability_url(action, day, service_time, size))
            slots = await extract_slots(page, day, size)
            if slots:
                dates.add(day)
                print(f"  {day}, {size} adultos: {', '.join(slots)}", flush=True)
        result[size] = dates
        label = "persona" if size == 1 else "personas"
        readable = ", ".join(sorted(dates)) if dates else "sin huecos detectados"
        print(f"[{datetime.now(ROME):%Y-%m-%d %H:%M:%S}] {size} {label}: {readable}", flush=True)
    return result


async def check_once(config: dict, show_browser: bool = False) -> dict[int, set[str]]:
    async with async_playwright() as p:
        launch_kwargs = {"headless": not show_browser}
        channel = os.environ.get("PLAYWRIGHT_CHANNEL", "").strip()
        if channel:
            launch_kwargs["channel"] = channel
        browser = await p.chromium.launch(**launch_kwargs)
        page = await browser.new_page(
            locale="it-IT", timezone_id=config.get("timezone", "Europe/Rome"),
            viewport={"width": 1280, "height": 900},
        )
        page.set_default_timeout(10000)
        try:
            return await scan_page(page, config)
        except Exception:
            await save_debug(page)
            raise
        finally:
            await browser.close()


def flatten(result: dict[int, set[str]]) -> set[str]:
    return {
        f"{size}|{date}"
        for size, dates in result.items()
        for date in dates
    }


def pretty_date(iso_date: str) -> str:
    d = datetime.strptime(iso_date, "%Y-%m-%d")

    weekdays = [
        "lunes", "martes", "miércoles", "jueves",
        "viernes", "sábado", "domingo",
    ]

    months = [
        "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]

    return f"{weekdays[d.weekday()]} {d.day} de {months[d.month - 1]}"


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--show-browser", action="store_true")
    parser.add_argument("--test-notification", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Consulta sin avisar ni cambiar state.json")
    args = parser.parse_args()

    config = load_config()

    if args.test_notification:
        notify(
            config,
            "BOB monitor: prueba OK",
            "Las notificaciones del monitor de GitHub funcionan correctamente.",
        )
        print("Notificación de prueba enviada.", flush=True)
        return 0

    if not args.dry_run and not str(config.get("notification", {}).get("topic", "")).strip():
        print("[ERROR] Falta NTFY_TOPIC. Configúralo como Secret o usa --dry-run.", file=sys.stderr)
        return 1
    previous_state = load_state()

    try:
        result = await check_once(config, show_browser=args.show_browser)
    except Exception as e:
        print(
            f"[ERROR] {type(e).__name__}: {e}",
            file=sys.stderr,
            flush=True,
        )
        return 1

    if args.dry_run:
        print("Prueba completada sin alertas ni cambios de estado.", flush=True)
        return 0

    active = flatten(result)
    previous = set(previous_state.get("active", []))
    initialized = bool(previous_state.get("initialized", False))

    new_slots = active - previous

    # En la primera ejecución avisará si ya hay algún hueco.
    if initialized or bool(config.get("notify_on_first_run", True)):
        for item in sorted(new_slots):
            size_s, date_s = item.split("|", 1)
            size = int(size_s)
            label = "persona" if size == 1 else "personas"

            notify(
                config,
                f"BOB: hueco para {size} {label}",
                (
                    f"Se ha detectado una fecha disponible para "
                    f"{size} {label}: {pretty_date(date_s)}.\n"
                    f"Consulta la sala y los horarios en la web. "
                    f"El monitor no reserva automáticamente."
                ),
            )

            print(
                f"ALERTA enviada: {size} {label} - {date_s}",
                flush=True,
            )

    if not initialized or active != previous:
        save_state(active)
        print("Estado guardado correctamente.", flush=True)
    else:
        print("Sin cambios respecto a la comprobación anterior.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
