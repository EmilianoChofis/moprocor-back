# moprocor-back

API de Arapack (FastAPI + MongoDB): cajas, láminas, pedidos y el **programa semanal de la
corrugadora**, que arma un optimizador determinista para combinar pedidos compatibles con el
menor refile posible.

## Requisitos

- Python 3.12
- MongoDB 7+ en `localhost:27017`. En esta máquina hay uno portable y aislado en
  `E:\Develop\mongodb-local` (`powershell -File E:\Develop\mongodb-local\start.ps1`).

## Arranque

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # Linux/Mac: .venv/bin/pip
cp .env.example .env                            # define JWT_SECRET (32+ caracteres)

python -m scripts.seed --reset      # datos de ejemplo (14 cajas, 6 láminas, 30 pedidos)
python -m scripts.create_user admin --role admin   # pide la contraseña (roles: admin/planner/viewer)
uvicorn main:app --host 127.0.0.1 --port 8000
```

Documentación interactiva: http://127.0.0.1:8000/docs

## Pruebas

```bash
python -m pytest -q
```

Usan la base `moprocor_test` (se borra en cada corrida); necesitan MongoDB arriba.

## Estructura

| Carpeta | Contenido |
|---|---|
| `scheduling/optimizer.py` | Reglas de combinación, refile, puntaje y secuencia de corridas (sin base de datos) |
| `scheduling/timeline.py` | Calendario: turnos, cambios de rollo y lo que no cabe en la semana |
| `services/program_planning_service.py` | Genera, reordena, publica y marca corridas producidas |
| `api/routes/` | Endpoints; todos requieren JWT salvo `/auth/login` |
| `api/deps.py` | Usuario actual y roles (`CanEdit` = admin/planner, `AdminOnly`) |
| `config/settings.py` | Toda la configuración (variables de entorno) |

## Reglas del optimizador

- Máximo 2 cajas por corrida y 4 salidas en total; solo se combinan cajas con mismo ECT,
  flauta, liner y tratamiento, y el ECT debe estar en la lámina.
- Refile = ancho del rollo − Σ(ancho × salidas); mínimo 4 cm. Más de 8 cm requiere
  autorización y solo se usa si no hay otra opción.
- Turno 08:30–22:00, lunes a sábado; 10 min por cambio de rollo; tratamiento al 70 % de velocidad.
- Los valores viven en `config/settings.py` y se pueden cambiar por variables de entorno.
