# Periféricos

App de Windows para controlar desde un solo lugar el mouse **Attack Shark X3** y los audífonos **Logitech PRO X** (con cable).

![Perfiles y juegos](docs/perfiles.png)

## Qué hace

- **Perfiles por juego:** cada uno guarda su DPI, macros y sonido. Se activa al abrir el juego y vuelve a «General» al cerrarlo.
- **Mouse:** DPI, frecuencia de sondeo, macros por botón, nivel de batería y aviso de batería baja.
- **Audífonos:** ecualizador de 5 bandas y retorno de voz.
- **Micrófono:** nivel, ecualizador de voz de Blue VO!CE y nivel general de salida.
- **Bandeja:** puede iniciar con Windows y quedarse junto al reloj.

## Requisitos

- Windows y Python 3 (desarrollada con Windows 11 y Python 3.15)
- Logitech G HUB abierto, solo para la página de micrófono

## Instalación

```
pip install -r requirements.txt
pythonw app.pyw
```

La configuración se guarda en `%APPDATA%\Perifericos\config.json`.

## Pruebas

```
python test_x3.py
```

No necesitan el mouse conectado.

## Archivos

| Archivo | Contenido |
| --- | --- |
| `app.pyw` | Interfaz y coordinación |
| `x3.py` | Protocolo del Attack Shark X3 |
| `prox.py` | Ecualizador y retorno de voz de los PRO X (HID++ 2.0) |
| `bluevoice.py`, `micvol.py` | Blue VO!CE a través de G HUB y nivel del micrófono |
| `profiles.py`, `games.py` | Perfiles y detección del juego abierto |
| `tray.py` | Icono de bandeja, avisos e inicio con Windows |
| `hidwin.py`, `keys.py` | Acceso HID y nombres de teclas |

## Aviso

Proyecto personal, sin relación con Attack Shark ni Logitech. El protocolo del mouse se obtuvo analizando su programa oficial y solo se probó con el receptor `1D57:FA60`; úsalo bajo tu propio riesgo. Algunos juegos en línea prohíben las macros.
