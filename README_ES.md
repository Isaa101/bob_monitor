# BOB reservas — monitor de Restoo (diciembre de 2026)

La web de BOB Alchimia a Spicchi cambió de ResDiary a Restoo.
Esta versión consulta el formulario oficial de Restoo:

https://bobalchimiaspicchi.myrestoo.net/it/reservar

- Comprueba grupos de 1 a 8 adultos en el intervalo que publica BOB: hoy y los cinco días siguientes.
- Solo considera una fecha disponible si ve algún horario realmente seleccionable.
- Incluye todas las zonas ofrecidas para adultos, también BOB Pocket (barra con carta distinta).
- Avisa por ntfy de nuevas combinaciones de fecha y número de personas.
- No selecciona horarios, no reserva y no solicita datos personales.
- Funciona cada 15 minutos aproximadamente, con consultas secuenciales y una pausa de 1,5 s entre ellas. GitHub Actions puede introducir retrasos.
- Si no reconoce la página, devuelve un error y no sustituye el estado por «sin huecos».

## A. Si ya tenías el repositorio en GitHub

1. Descomprime este ZIP.
2. En tu repositorio existente, sustituye estos cuatro archivos y conserva la estructura:
   - `bob_monitor.py`
   - `config.json` (si tenías otros ajustes, revisa antes `party_sizes`)
   - `.github/workflows/bob-monitor.yml`
   - `README_ES.md`
3. Opcional: sube también `test_restoo.py` y `test_unit.py` para conservar las pruebas.
4. No borres ni sustituyas `state.json` si quieres conservar el historial.
   Los otros dos workflows, `keepalive.yml` y `test-ntfy.yml`, no cambian.
5. Comprueba que has guardado todo en la rama predeterminada (normalmente main).

## B. Activar los avisos (para ambos casos)

1. En GitHub entra al repositorio, en **Settings → Secrets and variables → Actions**.
2. Comprueba que existe el secret `NTFY_TOPIC`. Si no existe, crea uno con el nombre de tu topic privado de ntfy, sin el prefijo https://ntfy.sh/.
3. En tu móvil, abre ntfy y suscríbete al mismo topic. No publiques ni compartas el topic.
4. En **Settings → Actions → General**, revisa que los workflows estén permitidos y que el repositorio permita escribir con el token del workflow (`contents: write` para actualizar `state.json`).
5. En **Actions**, activa los workflows si aparece **Enable workflow**.
6. Selecciona **Probar notificacion ntfy → Run workflow → Run workflow** (rama predeterminada). Debería llegar un aviso «BOB monitor: prueba OK».
7. Selecciona **BOB reservas monitor → Run workflow → Run workflow**. Abre esa ejecución, el job `monitor` y el paso **Comprobar disponibilidad BOB**. Debes ver una línea por cada grupo, hasta 8, y posiblemente alertas si hay fechas libres.
8. En **Actions → Mantener monitor activo**, comprueba que esté habilitado. Se ejecuta una vez al mes para mantener la actividad del repositorio.

Si la prueba completa termina con éxito, las siguientes comprobaciones quedan programadas automáticamente; puedes apagar el ordenador.

## C. Si no conservas el repositorio original

Crea en GitHub un repositorio nuevo y coloca todos los archivos y carpetas de este ZIP en su raíz.
Asegúrate de incluir la carpeta oculta `.github/workflows/`.
Si quieres utilizar runners estándar gratuitos en un repositorio público, no publiques información personal ni el topic de ntfy: guárdalo únicamente como secret.
Continúa con la sección B.

## D. Elegir el número de comensales

En `config.json`, `party_sizes` contiene por defecto los valores del 1 al 8.
Si buscas una mesa exclusivamente para dos adultos, puedes poner:
```json
"party_sizes": [2]
```
Eso reduce el número de consultas. La versión actual consulta como adultos, sin menores.

## E. Prueba local (Windows / PowerShell)

En la carpeta que contiene `bob_monitor.py`:
```powershell
python -m pip install -r requirements.txt
python -m playwright install chromium
python bob_monitor.py --once --dry-run
```
La opción `--dry-run` no envía alertas ni modifica state.json.
Para probar ntfy y ejecutar de verdad, define NTFY_TOPIC localmente con el valor privado:
```powershell
$env:NTFY_TOPIC = "TU_TOPIC_PRIVADO"
python bob_monitor.py --test-notification
python bob_monitor.py --once
```
No escribas el topic en config.json ni lo subas a GitHub.
El programa realiza una sola pasada; GitHub Actions es el que la repite periódicamente.
Si quieres ver la ventana durante una prueba, añade `--show-browser`.

## F. Pruebas y diagnóstico

Las pruebas unitarias no requieren navegador y simulan las respuestas de los selectores: 

```
python -m unittest -v test_unit.py
```

Las pruebas de integración offline usan páginas HTML simuladas basadas en los selectores observados de Restoo. Requieren Playwright y Chromium instalados.
```
python -m unittest -v test_restoo.py
```
Se comprueban las fechas candidatas, los horarios reales frente a los no disponibles, la respuesta sin mesas y los cambios inesperados de página.
No son una ejecución en vivo del workflow de GitHub: completa los pasos B.6 y B.7 antes de confiar en los avisos.

Si se obtiene un error de HTTP, selector o calendario, mira el log de GitHub Actions y no interpretes ese error como falta de reservas.
El runner debe poder acceder a Restoo desde su red. No se intenta eludir restricciones.

## Frecuencia y estado

El cron `2,17,32,47 * * * *` solicita una ejecución cuatro veces por hora.
El monitor guarda las combinaciones detectadas en `state.json` únicamente cuando cambian.
Si desaparece una combinación y regresa más adelante, volverá a avisar.
No avisa de otros horarios nuevos de una misma fecha mientras esa fecha siga disponible para el mismo tamaño de grupo.

