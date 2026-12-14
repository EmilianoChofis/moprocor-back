# moprocor-back

API de Arapack (FastAPI + PostgreSQL): cajas, láminas, pedidos y el **programa semanal de la
corrugadora**, que arma un optimizador determinista para combinar pedidos compatibles con el
menor refile posible.

## Requisitos

- Python 3.12
- PostgreSQL 15+ (con la extensión `pg_trgm`, incluida en PostgreSQL). En esta máquina hay uno
  portable y aislado en `E:\Develop\postgres-local` (`powershell -File E:\Develop\postgres-local\start.ps1`;
  ver su README para respaldos).

## Arranque

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # Linux/Mac: .venv/bin/pip
cp .env.example .env                            # DATABASE_URL y JWT_SECRET (32+ caracteres)

alembic upgrade head                # crea o actualiza las tablas
python -m scripts.seed --reset      # datos de ejemplo (14 cajas, 6 láminas, 30 pedidos)
python -m scripts.create_user admin --role admin   # pide la contraseña (roles: admin/planner/viewer)
uvicorn main:app --host 127.0.0.1 --port 8000
```

Documentación interactiva: http://127.0.0.1:8000/docs

## Pruebas

```bash
python -m pytest -q
```

Usan la base `moprocor_test` del mismo servidor (se recrea con las migraciones en cada corrida);
necesitan PostgreSQL arriba.

## Base de datos

- Tablas en `db/tables.py`; cambios de esquema con Alembic:
  `alembic revision --autogenerate -m "descripción"` y luego `alembic upgrade head`.
- Integridad en la base: pedidos, láminas, comodines y corridas apuntan a cajas y pedidos que
  existen (llaves foráneas). Renombrar una caja se propaga solo (`ON UPDATE CASCADE`).
- Cada petición es una transacción: si algo falla, no queda nada a medias.
- Generar, reordenar, publicar y marcar corridas toman un lock de PostgreSQL
  (`pg_advisory_xact_lock`), así que es seguro con varios procesos o servidores.
- Fechas en `timestamptz`; la API responde en hora de la planta (`TIMEZONE`), p. ej.
  `2026-12-14T08:30:00-06:00`. Dinero en `numeric` (sin errores de redondeo).
- Los PDF de las cajas se guardan en la base (entran en los respaldos).
- Bitácora de cambios en `audit_log`; los administradores la consultan en `GET /v1/audit`.
- `scripts/migrate_from_mongo.py`: migración única desde la versión anterior en MongoDB.

## API (v1)

Todo vive bajo `/v1` (la documentación interactiva está en `/docs`). Cada registro trae `id` (UUID);
las órdenes se identifican por su lote. Las listas devuelven
`{items, total, page, pages, page_size}` y aceptan `q` (búsqueda literal), `page` y `page_size`
(10 por defecto, hasta 1000).

| Recurso | Rutas |
|---|---|
| Sesión | `POST /v1/auth/login`, `GET /v1/auth/me` |
| Usuarios y bitácora (admin) | `GET/POST /v1/users`, `GET /v1/audit` |
| Cajas | `GET/POST /v1/boxes` (alta multipart), `GET/PUT /v1/boxes/{id}`, `PATCH /v1/boxes/{id}/status`, `GET /v1/boxes/{id}/pdf`, `GET /v1/boxes/counts`, `/symbols`, `/lookup?symbol=`, `/compatibility?symbol=` |
| Láminas | `GET/POST /v1/sheets`, `GET/PATCH /v1/sheets/{id}` (parcial; `{"status": false}` desactiva), `GET /v1/sheets/{id}/summary`, `/counts`, `/fit-counts`, `/preview-fits` |
| Órdenes | `GET/POST /v1/orders?view=`, `GET/PATCH /v1/orders/{lote}` (fecha y/o cantidad), `PATCH /v1/orders/{lote}/status`, `POST /v1/orders/{lote}/shipments`, `POST /v1/orders/{lote}/shipments/{n}/complete`, `GET /v1/orders/{lote}/runs`, `/counts`, `/defaults`, `/recent`, `/backorders`, `/stats/month` |
| Programa | `GET /v1/programs/{año}/{semana}`, `POST …/generate?force=`, `POST /v1/programs/{id}/publish`, `PUT /v1/programs/{id}/order`, `DELETE /v1/programs/{id}/runs/{run_key}`, `PATCH /v1/runs/{id}` |
| Selecciones | `GET/PUT /v1/selections/sheets`, `GET/PUT /v1/selections/wildcards` |

## Estructura

| Carpeta | Contenido |
|---|---|
| `scheduling/optimizer.py` | Reglas de combinación, refile, puntaje y secuencia de corridas (sin base de datos) |
| `scheduling/timeline.py` | Calendario: turnos, cambios de rollo y lo que no cabe en la semana |
| `services/program_planning_service.py` | Genera, reordena, publica y marca corridas producidas |
| `api/routes/` | Endpoints bajo `/v1`; todos requieren JWT salvo `/v1/auth/login` y `/v1/health` |
| `api/deps.py` | Usuario actual y roles (`Editor` = admin/planner, `Admin`) |
| `db/tables.py` | Tablas de PostgreSQL (SQLAlchemy) |
| `migrations/` | Migraciones de Alembic |
| `models/` | Esquemas de la API (Pydantic) |
| `config/settings.py` | Toda la configuración (variables de entorno) |

## Reglas del optimizador

- Máximo 2 cajas por corrida y 4 salidas en total; solo se combinan cajas con mismo ECT,
  flauta, liner y tratamiento, y el ECT debe estar en la lámina.
- Refile = ancho del rollo − Σ(ancho × salidas); mínimo 4 cm. Más de 8 cm requiere
  autorización y solo se usa si no hay otra opción.
- Turno 08:30–22:00, lunes a sábado; 10 min por cambio de rollo; tratamiento al 70 % de velocidad.
- Los valores viven en `config/settings.py` y se pueden cambiar por variables de entorno.
