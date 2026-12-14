# My Club – Prototipo MVP (contexto para Claude Code)

## Objetivo
Prototipo navegable e interactivo de **My Club**, app para administrar clubes deportivos, asociaciones y
federaciones de Chile (todos los deportes). Sirve para visualizar y validar el producto. El **modo demo** usa datos de ejemplo
en `localStorage` (clave `myclub-demo-v1`, versión de estado 3). El **modo real** usa Supabase (ver abajo).

**Publicación:** GitHub Pages en https://demo.app-myclub.cl/ y en https://app-myclub.cl/app/ (la página web está en https://app-myclub.cl/, repo `my-club-web`, y sus botones INGRESAR y Probar la demo abren /app/). Cada vez que se sube la app, copiarla también a la web con `tools/publicar_web.sh <copia de my-club-web>` y subir la carpeta `app/` de ese repo; si no, app-myclub.cl/app queda con la versión anterior.
El archivo `CNAME` conecta ese dominio: no borrarlo. Hacer `git pull` antes de cada push. El enlace `?demo=1` de la página web
abre el ingreso con demo / demo ya escritos.

## Formato (obligatorio)
- Logo: `tools/logo-original.png`; `tools/generar_iconos.py` genera `icons/logo.png`, `icons/escudo.png` y los íconos de instalación.
- PWA instalable en iPhone, sin frameworks, sin CDN ni recursos externos, sin paso de compilación.
- Archivos: `index.html` (HTML + CSS + JS juntos), `config.js` (conexión), `manifest.webmanifest`, `sw.js` (caché offline), `icons/` (180, 192, 512 px), `i18n/` (traducciones generadas).
- Mobile-first 390 × 844, zonas seguras `env(safe-area-inset-*)`, metas Apple, a pantalla completa desde la pantalla de inicio.
- Navegación por hash (`#/ruta`). En escritorio se ve centrado como un teléfono.
- Se escribe todo en español de Chile (montos `$25.000`); se traduce al mostrarse (ver **Idiomas**).

## Diseño
- Principal `#1F4E79`, acento `#1BAF7A`, fondos claros, modo oscuro automático (`prefers-color-scheme`).
- Tipografía del sistema (-apple-system / SF Pro). Esquinas 12–16 px, tarjetas, íconos SVG en línea.
- Barra de pestañas inferior estilo iOS (máx. 5, cambia por rol), campana de notificaciones con contador.
- Botones ≥ 44 px, transiciones suaves, estados vacíos, toasts de confirmación.

## Estructura de `index.html` (secciones comentadas)
1. UTILIDADES (formato CLP, fechas, RUT, días hábiles y feriados de Chile)
2. DATOS DE EJEMPLO (`seed()` genera todo relativo a la fecha del primer uso)
3. ESTADO (`S`, `save()`, `load()`, `commit()`), identidad por rol (`me()`)
4. LÓGICA DE NEGOCIO (pagos, transferencias, renuncias/bajas, plazos, aprobaciones)
5. COMPONENTES (íconos, tarjetas, listas, hojas inferiores, toasts, gráficos SVG, QR SVG)
6. PANTALLAS (compartidas y por rol)
7. RUTAS y arranque

Las acciones de la UI viven en el objeto global `A` (`onclick="A.algo('id')"`).

## Cuentas e ingreso
- **Ingreso:** solo email, clave, INGRESAR (naranjo) y REGISTRARSE (calipso). Cuentas demo con clave `demo`: `demo@myclub.cl` (deportista), `apoderado@`, `entrenador@`, `club@`, `federacion@` y `proveedor@myclub.cl`.
- **Registro:** `#/registro` lista 6 tipos (Club, Deportista, Apoderado, Entrenador, Federación, Proveedor); al tocar uno se despliega su formulario y termina en "Completar Registro".
- **Club reemplazó a Directivo en toda la interfaz.** El identificador interno del rol sigue siendo `directivo` (rutas `/d/...`, `S.users.directivo`); el tipo de cuenta es `club`.
- **Datos base:** nombre, RUT, email y teléfono, más una clave de prueba para poder ingresar.
- **ID único correlativo:** letra del perfil + 8 dígitos (C, D, A, E, F, P). `S.idSeq` guarda los contadores. El ID de una cuenta Club es el ID del club.
- **Búsqueda de clubes:** `linkBox` busca por nombre o ID mientras se escribe y lista logos. En modo real usa `search_clubs`, abierta también sin sesión, con solo datos públicos del club.
- **Vinculación:** Deportista por `#/unirme` (pide deporte); Apoderado y Entrenador por `#/vincular`. El club aprueba en Solicitudes.
- **Perfil:** `#/perfil/editar` permite foto (logo en Club) y editar datos, salvo nombre, RUT y fecha de nacimiento o constitución.
- **Ficha del club:** `#/club/:id`, una sola por club (`S.clubs`), vista por todas las cuentas vinculadas.
- Cuenta sin club o sin pupilos: `gated()` y `gateScreen()` reemplazan las pantallas que dependen de esos datos.

## Requisitos de tiendas ya en la app
Eliminar cuenta (`A.deleteAsk`), páginas públicas `#/legal/privacidad`, `terminos`, `eliminar-cuenta` y `contacto` (borradores, con correo de soporte pendiente), filtro de lenguaje, reportar y bloquear en muro y chat, y bandeja de reportes en Reclamos. `capacitor.config.json` y `package.json` preparan iOS y Android, pero aún no se han compilado.

## Modo real (Supabase)
- **Proyecto:** `plehacherjnbhnodykmy`, región `sa-east-1` (São Paulo), organización MY CLUB, repositorio conectado. Reemplazó a un proyecto en Oregón, ya eliminado. Las migraciones se aplicaron a mano en SQL Editor.
- `config.js` trae la URL del proyecto (`plehacherjnbhnodykmy`) y la clave publicable, ambas públicas por diseño. Vacío, la app es solo demo. Nunca poner ahí una clave secreta.
- Las cuentas demo funcionan siempre con datos locales; cualquier otro email usa la base. En modo real `S` es una copia en memoria, no se guarda en localStorage (`S.session.real`).
- `supabase/migrations/`: esquema, RLS y funciones. El navegador solo lee por RLS; **toda escritura pasa por funciones SQL**, sin INSERT/UPDATE/DELETE directos. Nombre, RUT y fechas los bloquea un trigger.
- Sección 15 de `index.html`: cliente `SB` (fetch, sin SDK ni dependencias), `hydrate()` y `real(nombre, fn)`, que reemplaza una acción de `A` solo en modo real sin tocar la versión demo.
- **Deportes del club:** `OLIMPICOS` más OTRO con texto libre, limitado por `SPORT_RE` y por `add_sport` en SQL, porque el nombre se imprime sin escapar en muchas plantillas. `SPORT_LIST` es solo la lista de los datos demo.
- **Menores de 14 (art. 16 quáter, Ley 21.719):** crean su cuenta, pero no pueden unirse a un club hasta tener un apoderado aceptado. Lo exige `_join` en SQL; `needsGuardian()` lo refleja en pantalla. Falta revisión legal.
- **Todos los módulos guardan en `records`** (`kind`, `id`, `data`). `save()` llama a `syncSoon()`, y `syncNow()` envía solo la diferencia con `_snap` a `save_records`, `save_memberships` y `send_notifs`. `SYNC` lista las colecciones. El servidor decide con `can_read_record` y `_can_write`: al agregar un tipo de dato hay que definirlo ahí y en `_kind_ok`.
- **Permisos clave:** finanzas solo el club; todo dato de club debe llevar `clubId` (sin él la base lo rechaza); el entrenador crea cobros pendientes solo a deportistas activos de su club y ve los que creó; un club solo cobra a deportistas que son o fueron suyos; un deportista solo cambia su asistencia, no el evento; un cobro se marca pagado solo con `apply_payment` (club o Mercado Pago). Si la base rechaza un cambio, la app recarga el estado real.
- **Directorio:** `directory()` entrega datos públicos de clubes y equipos, para transferencias, torneos y marketplace.
- **Categorías y matrícula:** `teams.matricula`. `set_sport_matricula` aplica a todo el deporte, `update_team` ajusta una categoría y actualiza cobros pendientes, y `resolve_join` carga la matrícula al aceptar. Una categoría con deportistas no se elimina.
- **Ingresos:** `A.incomeSheet(tipo)` cobra a todo el club, un deporte o una categoría (`incomeScopes`), una vez por deportista. Los tipos son `INCOME_TYPES` más los cargos propios (`incomeCats`). El tipo va en `charge.cat` y es la categoría del ingreso al pagarse (`apply_payment`).
- **Mensajes masivos:** `broadcasts` llevan `sport` y `teamIds`; `bcFits` decide quién los ve y `send_notifs` filtra los avisos con `teams` y `sport`.
- **Directivos:** tipo de cuenta `dirigente` (ID con M, rol interno `directivo`, en pantalla "Directivo"). El club crea la ficha en `#/d/directivos` (`club_directors`, `save_director`) con email, RUT y funciones (`DIR_PERMS`); la persona se registra con esos datos y `register_account` la vincula. `canDo`, `TILE_PERM` y `ROUTE_PERM` ocultan menús, y en la base rigen `_club_can`, `_admin_any` y `_kind_perm`. Perfil del club, cuenta y pagos en línea y directivos son solo de la cuenta del club. Un email con otra cuenta de My Club no puede ser directivo. `club_guardians` lista apoderados.
- **Cuerpo técnico:** `#/d/cuerpo`, tipo `techStaff`. `pay_staff` exige el archivo (liquidación o boleta), registra `staffPays` y el egreso. Los archivos están en `staff_docs`, fuera de `my_state`, y se leen con `staff_doc`.
- **Infraestructura:** `#/d/infra`, tipos `facilities` y `bookings`, con horarios semanales.
- **Partidos y torneos:** `create_match` guarda un `incomeItems` con `minPlayers`. `confirm_participation` crea el evento (`cv_<item>_<team>`) y los cobros (`due` = fecha del partido) recién al alcanzar el mínimo; después, cada nuevo confirmado se cobra de inmediato.
- **Encuestas:** tablas `surveys` y `survey_responses`, sin acceso directo; solo `save_survey`, `answer_survey`, `set_survey_status` y `my_surveys`. Quien administra ve respuestas sin identificar a nadie.
- **Entrenadores por deporte y categoría:** `/d/deportes` muestra cada deporte como tarjeta con su pictograma; `/d/deportes/:sp` abre sus categorías. El entrenador a cargo del deporte (`clubs.sport_coaches`, `set_sport_coach`) y el de cada categoría (`teams.coach_id` + `teams.coach` con el nombre, vía `coachId` en `add_team`/`update_team`) se eligen solo entre entrenadores con vínculo aceptado (`_club_coach`). Un nombre escrito a mano (`set_team_coach`, cuerpo técnico) deja `coach_id` en null.
- **Estado por mensualidades:** cada mensualidad vence el último día de su mes. `my_fee_months` (club y deporte) y `memStatus` en la app dan 0–2 meses vencidos Hábil (verde), 3–4 En revisión (amarillo), 5 o más Suspendido (rojo, no convocable). Se calcula, no se guarda; `memberships.status` queda para los trámites. La matrícula y los demás cobros no cuentan.
- **Reglas de cobro:** matrícula única y sin vencimiento; mensualidad con `teams.mensualidad` y `feeRules` por deportista, vence a fin de mes, generada por `run_monthly` al ingresar alguien del club; `PART_TYPES` se cobra solo al confirmar (`confirm_participation`) y admite abonos (`_apply_partial`).
- **Mercado Pago por club:** cada club pega su Access Token en Perfil → Cuenta y pagos en línea (`set_club_pay_key`). Queda en `club_pay_keys`, sin acceso para la app; `clubs.pay_provider` solo dice si está conectado. `mp-crear-pago` y `mp-webhook` (sin desplegar) usan el token del club, y `confirm_payment` compara club y monto. Pendiente: guardar el token con Supabase Vault y sumar Flow, Khipu o Webpay. La cuenta para transferencias es el dato `clubPay`.
- **Sin conectar por diseño:** QR escaneable, notificaciones al teléfono y carga masiva por CSV.
- **Socios del club:** Deportistas (`#/d/jugadores`), Apoderados (`#/d/apoderados`) y Entrenadores (`#/d/entrenadores`) tienen cada uno AGREGAR y CARGA MASIVA (`socioBtns`), que abren directo el formulario o la planilla de ese tipo (`CM`, `CM_BACK`). Deportista: nombre, RUT, fecha de nacimiento, email y teléfono (`addPlayer`). Apoderado y entrenador: nombre, email y teléfono (`addContact`); el RUT lo escriben al activar. La planilla `.xlsx` se arma en el navegador sin librerías y se sube `.xlsx` o `.csv`; `#/d/carga` valida (email único, planilla equivocada) y agrega los válidos. En Plantel, el entrenador tiene AGREGAR con Deportista o Apoderado (`addSocioSheet`). Las estadísticas federadas cuentan clubes por región; las demás cifras aún no se calculan.
- **Invitación por correo (`S.invites`):** cada socio con email recibe una invitación (`sendInvite`). En el prototipo el correo es simulado: `A.mailSheet` lo muestra y su botón abre `#/invitacion/:token`, donde la persona crea su clave, confirma su vinculación con el club y acepta términos (`inviteAccept`), o indica que no pertenece (`inviteReject`, quita la inscripción y avisa al club). La cuenta queda local con `invited: true` y entra por el ingreso normal. El apoderado escribe su RUT al activar (el club solo da nombre, email y teléfono) y luego vincula a sus hijos con su ID. Un deportista menor de 14 sin apoderado aceptado ve en Inicio `MSG_MENOR_14_HOME` (`minorBlock`); los de 14 o más no ven aviso, pero un apoderado puede vincularlos igual (hasta 17 años). `actPage` y `actForm` dibujan y validan la activación en ambos modos. El usuario demo lo prueba y queda solo en su equipo.
- **Invitaciones en modo real** (migración `20261127120000_invitaciones.sql`, función `invitar-socios`, guía `supabase/CONFIGURAR_INVITACIONES.md`): `realAdd` llama a `club_add_members` (club con permiso `deportistas`, o entrenador con vínculo aceptado salvo para inscribir entrenadores; crea `players` con `invited_by`, membresía hábil e invitación) y luego a la función, que con la clave de servicio pide `invites_to_send` y envía con `/auth/v1/invite` (plantilla `supabase/plantillas/invitacion.html`, SMTP de Resend). El enlace trae `type=invite`: `enterReal` encuentra `invite_info` y abre `#/activar`, que guarda la clave (`updateUser`) y llama a `accept_invite`, o a `reject_invite` (quita la inscripción y borra el usuario de Auth). `my_state` trae `invites`. La inscripción por el club no pasa por `_join`, así que no exige apoderado a los menores de 14: falta revisión legal. Pruebas: `tools/probar_invitaciones.py` (64 comprobaciones).
- **Panel Master** (sección 16, migración `20261128120000_master.sql`, guía `supabase/CONFIGURAR_MASTER.md`): administración de My Club, solo en modo real; no existe en el demo ni en el registro. Entra quien tenga su email en `platform_admins` (`master_me`, rol interno `master`, rutas `#/master...`, pestañas propias). El dueño (`owner`) se agrega solo por SQL y no se modifica desde la app; los demás usuarios Master tienen accesos `M_PERMS` (cuentas, finanzas, tarifas, descuentos, promociones, usuarios), y nadie entrega accesos que no tiene ni se edita a sí mismo. Todo pasa por `master_data`, `master_save` y `master_delete`; las tablas `platform_*` no tienen acceso directo. Cobro: por usuario desde la migración `cobro_por_usuario` (ver abajo; `mBill(cuenta, mes)` lee `user_charges`). Ingresos y egresos se registran a mano (`platform_moves`). Si el email también tiene cuenta, `enterReal(true)` la abre y Perfil muestra "Panel Master". Quien no tiene cuenta crea su clave en `#/master-clave` (signup con `admin: true`; si no es Master, la app borra ese usuario). **Estado de los clubes (modelo anterior, reemplazado por el cobro por usuario):** `platform_charges` guardaba la mensualidad de My Club de cada club y mes (`_platform_bill`, desde `platform_settings.billing_start`; el mes en curso se recalcula mientras no tenga pagos). Vence el último día del mes; `_club_state` da 0–2 meses impagos Activo, 3–4 En revisión, 5 o más Inactivo, salvo que el dueño lo fije (`clubs.platform_status`: auto, activo, inactivo; solo el owner). Un club inactivo solo ve y paga: el trigger `_club_inactive_guard` (records, memberships, teams, clubs, club_directors, club_invites, links, surveys, staff_docs, club_pay_keys) rechaza cambios de su cuenta, directivos y entrenadores, y la app bloquea sus acciones salvo `INACTIVO_OK`. El club ve su estado y paga en `#/d/myclub` (`club_billing`, `club_report_payment`): elige meses, ve las formas de pago de My Club (`platform_pay_methods`, en Más → Formas de pago) y avisa que pagó; el Master confirma en Ingresos y egresos (`master_save('reporte')` reparte el monto entre los meses más antiguos). **Pagos al club:** en `#/pagos` se marcan varios cobros y se suman; `#/pagar/:ids` muestra la cuenta del club, las otras formas de pago que el club agregó en Cuenta y pagos en línea (`clubPay.methods`: transferencia, link de pago u otra) y "Avisar al club que pagué", que le envía un aviso con enlace a esos cobros para que registre el pago. Pruebas: `tools/probar_master.py` (97 comprobaciones).
- **Deuda y descuento en la carga masiva** (migración `20261129120000_carga_deudas.sql`): la planilla de deportistas trae además Deuda y % Descuento (opcionales; `cmMoney`, `cmPct`), y `#/d/carga` permite elegir una categoría (`cmTarget`). La deuda queda como cobro `extraordinaria` "Deuda al dd-mm-aaaa" (`deuda_<jugador>`, vence el día de la carga, pago parcial, no cambia el estado). Cada deportista de la carga masiva recibe una regla `feeRules` con `from` = mes siguiente y su descuento: `_gen_monthly` y `genMonthly` no cobran meses anteriores a `from`, y `feeApply` conserva `from` mientras no llegue ese mes. Solo quien tiene permiso `finanzas` carga deudas y descuentos (`club_add_members`, filas con `fromNext`). Pruebas: `tools/probar_carga.py` (29 comprobaciones).
- **Apoderado en la carga masiva** (migración `20261213120000_apoderado_en_carga.sql`, prueba `tools/probar_apoderado_carga.py`): la planilla de deportistas trae Apoderado, Fono apoderado (WhatsApp, se normaliza a +569… con `waPhone`) y Email apoderado. El apoderado es obligatorio bajo 14 años y opcional desde los 14; `cmParse` (`r.g`) y `club_add_members` (`gname`, `gemail`, `gphone`) validan lo mismo. Cada deportista y cada apoderado con email reciben la invitación de `invitar-socios` para crear su clave; los hermanos con el mismo email de apoderado comparten una invitación (`club_invites.player_ids`), y si el apoderado ya tiene cuenta de apoderado queda vinculado al subir la planilla (con aviso). Al activar, `accept_invite` crea los `guardian_links` aceptados; `my_guardian_links` ya muestra pupilos sin cuenta propia. En el demo lo hace `cmGuardian`. El formulario Agregar deportista tiene los mismos campos.
- **Pago en línea de la mensualidad de My Club** (migración `20261130120000_pago_myclub_mp.sql`, funciones `myclub-pagar` y `myclub-webhook`, guía `supabase/CONFIGURAR_PAGO_MYCLUB.md`): el dinero va a la cuenta de Mercado Pago de My Club, cuyo Access Token es el secreto `MP_MYCLUB_TOKEN` de las funciones (nunca en la base ni en la app). El Master lo muestra u oculta en Formas de pago (`master_online_pay`, `platform_settings.online_pay`; `club_billing` trae `online`). En `#/d/myclub`, `A.mcOnline` (permitido a clubes inactivos, `INACTIVO_OK`) llama a `myclub-pagar`, que pide a `club_mp_start` el monto con la sesión del club (solo pesos, sin pago informado pendiente; guarda `platform_mp_payments`) y crea la preferencia con vuelta a `?pago=myclub#/d/myclub`. `myclub-webhook` valida la firma si hay `MP_MYCLUB_WEBHOOK_SECRET`, consulta el pago a Mercado Pago y llama a `platform_mp_confirm` (solo service_role): compara el monto, reparte entre los meses más antiguos como `platform_moves` "Mercado Pago · <id>" (lo que sobra queda como saldo a favor), no repite un aviso y avisa al club. `render` quita los parámetros que Mercado Pago pega a la ruta y `mcVuelta` informa y recarga. Pruebas: `tools/probar_pago_myclub.py` (34 comprobaciones).
- **Cobro de My Club por usuario** (migración `20261211120000_cobro_por_usuario.sql`, reemplaza el cobro por deportista hábil del club): cada cuenta paga `price_clp` ($1.000) por usuario al mes si el país (`accounts.country`) de quien paga es CL y `price_usd` (US$ 1) si no. Deportistas, apoderados, entrenadores y proveedores pagan 1 usuario; el club y la federación pagan su cuenta más cada directivo activo con cuenta creada a más tardar ese mes (`_user_units`, `user_charges.users`). El directivo activo no paga aparte: `_payer` devuelve la cuenta del club, `_user_state` le da el estado de esa cuenta (salvo estado fijado a mano) y `my_billing` (`covered`, `payerName`), `my_report_payment` y `my_mp_start` trabajan sobre la cuenta del club. Exento: el deportista con cuenta que está en uno o más clubes y ninguno cobra mensualidad (`teams.mensualidad` o `feeRules`); sin club, paga (`_user_exempt`). `user_charges` guarda cada cuenta y mes desde `billing_start` (se fijó en el mes de la migración: no se cobran meses anteriores) o desde el alta; el mes en curso se recalcula mientras no tenga pagos (`_user_bill`). Promociones y descuentos: ver **Beneficio del club** abajo. Estado (`_user_state`, meses vencidos: cada mes vence el último día): 0–1 Hábil, 2 En revisión, 3 o más Inhabilitado, salvo `accounts.platform_status` (auto, habil, inhabilitado; solo el owner, `master_save('estado')`). Un mes con pago informado pendiente no cuenta como deuda: al tocar "Ya pagué" (`my_report_payment`) la cuenta vuelve a hábil de inmediato; si el Master lo rechaza, vuelve la deuda. `_club_inactive_guard` ahora rechaza cambios de quien está inhabilitado (`auth.uid()`; también en players y survey_responses); `delete_my_account` sigue permitido. App (sección 16, `MB()`, `mcBarra`): en revisión `#phone.st-rev` pone todo en gris y operativo con el botón PAGAR amarillo flotante (`#paybar`); inhabilitado `#phone.st-inh` gris y sin clics, solo el PAGAR rojo; hábil: tarjeta con PAGAR en el inicio si hay saldo y `#/mi-mensualidad` (también `#/d/myclub`, vuelta de Mercado Pago) desde Perfil. Todos los PAGAR abren `A.pagarSheet`, que usa el **link de pago** del Master (`platform_settings.pay_link`, Formas de pago, `master_save('link')`; acepta `{monto}`, `{meses}` e `{id}`), Mercado Pago si está activo, las otras formas de pago y "Ya pagué". `set_my_country` cambia el país del usuario; el Master lo cambia por cuenta (`master_save('pais', {account})`). `club_billing`, `club_report_payment` y `club_mp_start` quedan como alias para la app anterior y la función `myclub-pagar` ya desplegada; `platform_mp_confirm` aplica el pago a la cuenta (`_user_apply`). Panel Master: estados y buscador de cuentas en Cuentas (`A.mAccSheet`), cobro por tipo de cuenta en Ingresos y egresos, pagos informados con el nombre de la cuenta. Demo: `demoBilling()` simula el estado (`S.demoBill`, selector "Simular estado" en Perfil y en Mensualidad My Club) y `A.demoPagar` deja hábil. Pruebas: `tools/probar_cobro_usuario.py` (59 comprobaciones); `probar_master.py` (97) y `probar_pago_myclub.py` (34) ya usan este modelo.
- **Beneficio del club** (migración `20261212120000_beneficio_club.sql`): los descuentos (`platform_discounts`) y las promociones de alcance `club` (`platform_promos.scope = 'club'` con `club_id`) rebajan la mensualidad de My Club de todos los usuarios registrados con el club (`_club_users` / `_user_clubs`): la cuenta del club (y sus directivos, que paga el club), los deportistas con cuenta hábiles o suspendidos, sus apoderados (`players.guardian_id` o `guardian_links` aceptado) y las cuentas con `links` aceptado (entrenadores, proveedores). `_user_calc(cuenta, mes)` da el monto y el texto `benefit` (`my_billing.benefit`, que el usuario ve en Mensualidad My Club y al pagar): primero la mejor promoción vigente (general, por país o de uno de sus clubes), después los descuentos del club que más le rebaja (no se suman entre clubes). Un descuento en monto fijo se rebaja a cada cuenta y solo si paga en la moneda del club. Solo cambia el mes en curso sin pagos. Panel Master: la ficha del club muestra descuentos, promociones del club y cuántos usuarios benefician (`master_data.clubs[].members`); en Promociones, "Usuarios de un club" pide el club. Pruebas: `tools/probar_beneficio_club.py` (42 comprobaciones, incluye el cuerpo técnico).
- **Cuerpo técnico pagado por el club** (migración `20261212130000_cuerpo_tecnico_club.sql`): el entrenador (profesor o cuerpo técnico, cuenta tipo `entrenador`) con vínculo aceptado (`links`) con un club no paga aparte, igual que el directivo: `_payer` devuelve la cuenta del club (primero el directivo; si tiene varios clubes, el del vínculo más antiguo) y `_user_units` del club suma su cuenta, cada directivo activo y cada entrenador que ese club paga (sin contar dos veces a quien está en dos clubes). Tiene el estado de la cuenta del club. El entrenador sin club paga su cuota. La ficha de cuerpo técnico (`techStaff`) sin vínculo no cambia quién paga, para que un club no pueda bloquear a alguien que no se vinculó. Demo: `demoBilling()` cubre al entrenador vinculado y suma `clubCoaches()` a los usuarios del club.
- **Lista de asistencia en 1 minuto** (solo app, sin migración): en el inicio del entrenador `listaHome()` muestra el botón PASAR LISTA HOY (`A.lista(tid)` abre el evento de hoy de la categoría o crea un entrenamiento con un toque), el % de asistencia del mes y el aviso de listas pendientes. `#/e/lista/:id`: tocar a cada deportista lo marca presente (`A.lMark`, se guarda al instante en `events.present`), "Todos" / "Nadie" (`A.lTodos`) y LISTO (`A.lListo`); `events.listAt` marca la lista como tomada aunque no viniera nadie (`listaTomada`). Pendiente: evento pasado de los últimos 14 días sin lista (`listasFaltan`). `#/asistencia-equipos` (entrenador y directivo; acceso "Pasar lista" o "Asistencia"): listas pendientes y % por categoría y mes (`asistMes`: presentes sobre deportistas no suspendidos de los eventos con lista); `#/asist/:tid`: % por deportista, de menor a mayor. Con base de datos el usuario demo solo consulta, como el resto de la app.
- **"Hoy hay que hacer"** (inicio del club y directivos, `hoyCard()` / `hoyTareas()`): tareas del día (asamblea en curso, solicitudes, aprobaciones, reclamos, cuotas vencidas, listas pendientes, eventos de hoy) y alertas de datos mal cargados (RUT no válido, menores sin apoderado, deportistas sin categoría o sin email ni teléfono, invitaciones con error, categorías sin entrenador o sin mensualidad, directivos sin cuenta, falta la cuenta bancaria). Cada fila lleva a la pantalla donde se resuelve y solo aparece si el directivo tiene esa función.
- `../MyClub_Guia_Publicacion_Tiendas.pdf` trae las check lists de publicación.

## Roles y usuarios demo
| Rol | Usuario demo | Pestañas |
|---|---|---|
| Deportista | Matías Rojas Fuentes – Los Halcones, Fútbol Adulto | Inicio, Calendario, Muro, Mensajes, Perfil |
| Apoderado | Carolina Muñoz Pérez – Tomás (Fútbol Sub-15, Los Halcones) y Sofía (Natación, Náutico Valparaíso) | Inicio, Pupilos, Pagos, Mensajes, Perfil |
| Entrenador | Rodrigo Saavedra – Head coach Fútbol, Los Halcones | Inicio, Partidos, Torneos, Mensajes, Perfil |
| Club | Club Deportivo Los Halcones (C00000001), a cargo de Patricia Lagos | Inicio, Finanzas, Aprobaciones, Mensajes, Perfil |
| Federación | Jorge Contreras – Federación de Fútbol (selector: nacional / asociaciones regionales) | Inicio, Dashboard, Comunicados, Estadísticas, Perfil |
| Proveedor | Deportes Andes SpA (selector de empresa demo) | Inicio, Catálogo, Cotizaciones, Torneos, Perfil |

Se cambia de rol desde **Perfil → Cambiar de rol** sin cerrar sesión.

## Rutas
- Compartidas: `#/login`, `#/registro`, `#/inicio`, `#/perfil`, `#/notificaciones`, `#/mensajes`, `#/chat/:id`,
  `#/pagar/:ids`, `#/comprobante/:id`, `#/verificar/:code`, `#/torneo/:id`, `#/encuestas`, `#/encuestas/nueva`, `#/encuestas/:id`, `#/encuesta/:id` (votaciones antiguas), `#/convocatorias`, `#/convocatorias/:id`,
  `#/marketplace`, `#/proveedor/:id`, `#/vincular`, `#/escanear`, `#/asamblea/:id`, `#/plazo/:id`, `#/calendario`, `#/muro`, `#/rutinas`.
- Jugador / Apoderado (sujeto = el jugador o el pupilo elegido): `#/asistencia`, `#/pagos`, `#/unirme`, `#/cambio-club`,
  `#/renuncia`, `#/tramites`.
- Jugador: `#/j/cv`, `#/j/cv-imprimir`, `#/j/certificado`, `#/j/credencial`.
- Apoderado: `#/a/pupilos`, `#/a/registrar-hijo`, `#/a/reportes`.
- Entrenador: `#/e/eventos`, `#/e/evento/:id`, `#/e/nuevo-evento`, `#/torneos`, `#/e/proponer`, 
  `#/e/masivo`, `#/e/rutinas`, `#/e/staff`, `#/e/carga`, `#/e/plantel`.
- Invitaciones (públicas): `#/invitacion/:token` (demo) y `#/activar` (enlace del correo real).
- Panel Master (solo modo real): `#/master`, `#/master/cuentas`, `#/master/finanzas`, `#/master/clubes`, `#/master/club/:id`, `#/master/promos`, `#/master/tarifas`, `#/master/usuarios`, `#/master/metodos`, `#/master/mas` y `#/master-clave` (pública). Todos los usuarios: `#/mi-mensualidad` (mensualidad de My Club; `#/d/myclub` es la misma pantalla).
- Club: `#/d/deportes`, `#/d/finanzas`, `#/d/aprobaciones`, `#/d/asambleas`, `#/d/solicitudes`, `#/d/bajas`,
  `#/d/reclamos`, `#/d/prestamos`, `#/d/prestamo/:id`, `#/d/jugadores`, `#/d/masivo`.
- Federación: `#/f/dashboard`, `#/f/comunicados`, `#/f/valores`, `#/f/ficha`, `#/f/estadisticas`, `#/f/clubes`.
- Proveedor: `#/p/perfil`, `#/p/catalogo`, `#/p/categorias`, `#/p/recintos`, `#/p/cotizaciones`, `#/p/cotizacion/:id`, `#/p/torneos`.

## Principios
- **Inicio personalizable** por rol: reordenar, fijar u ocultar accesos (modo "Editar inicio"), guardado en localStorage.
- **Varios deportes por club**; un jugador pertenece a **un solo club por deporte**.
- **Pagos simulados** (Webpay / Mercado Pago de ejemplo, sin datos de tarjeta) que terminan en comprobante.
- **Documentos verificables** con QR dibujado en SVG y código `MC-XXXX-XXXX` verificable en `#/verificar/:code`.

## Idiomas
Español (base), inglés, portugués y francés. El globo arriba a la derecha (ingreso, y en Inicio de cada cuenta) y "Idioma" en
Perfil abren el selector; la elección queda en `localStorage.mc_lang` y recarga la página. Sin elección, sigue el idioma del
teléfono (si no es uno de los cuatro, español).
- **El código se sigue escribiendo solo en español.** Un script en `<head>` carga `i18n/{en,pt,fr}.js` y un `MutationObserver`
  traduce al vuelo textos, `placeholder`, `aria-label`, `title` y `alt` (función `tr()`), incluidas fechas y los mensajes de
  error de la base. Lo que va dentro de `data-notr` no se traduce. Los datos escritos por usuarios no se traducen.
- **Al agregar o cambiar textos:** `python3 tools/i18n/extraer.py` deja los nuevos en `tools/i18n/pendientes.json`; se
  traducen en `tools/i18n/textos.json` (`"español": ["inglés", "portugués", "francés"]`, o `null` si no se traduce, como
  nombres propios) y `python3 tools/i18n/generar.py` regenera `i18n/*.js`. Las partes variables de un texto (`${...}` en el
  código, `%` en SQL) son `\u0000` en la clave y `{1}`, `{2}`… en la traducción. Subir `?v=` en el `<head>` y en `sw.js`
  junto con `CACHE`.
- Frases que el código arma por partes y el extractor no ve: agregarlas a mano a `textos.json` como patrón.
- Vocabulario: deportista = athlete / atleta / athlète; apoderado = guardian / responsável / tuteur; directivo = board member /
  diretor / dirigeant; hábil = eligible / apto / éligible. En francés se tutea.
- La planilla de carga masiva se descarga con los títulos en el idioma elegido y se lee en cualquiera de los cuatro.
- Los correos de Supabase (confirmación, invitación, recuperar clave) siguen en un solo idioma.
- Las pruebas con Playwright fijan `locale='es-CL'` para que la app salga en español.

## Reglas de negocio
1. Incorporación (el texto se mantiene exacto y dice "jugador", aunque en el resto de la app es "deportista"): mensaje exacto "El club ha recibido su solicitud de incorporación. Cuando el club la acepte, aparecerá como jugador hábil." Estado "Pendiente" hasta que el directorio acepte.
2. El deportista, adulto o menor, crea su cuenta y se vincula con el ID del club y su deporte. El apoderado puede registrar a un menor sin cuenta, o vincularse a uno con cuenta usando su ID (D...). Como los ID son correlativos, el vínculo requiere que el deportista lo acepte (`guardian_links`); sin aceptar, el apoderado no ve nada del menor. Pueden ser varios apoderados. Menores de 14 sin apoderado aceptado no se unen a un club.
3. Transferencia: sin deuda → automática tras pagar el pase. Con deuda → requiere autorización del club de origen.
4. Renuncia / baja: la parte afectada recibe los motivos; plazo de **10 días hábiles** (lun–vie, sin feriados de Chile) para reclamar o subsanar, con cuenta regresiva y fecha límite.
5. Durante el plazo: jugador "Suspendido" en ese deporte (insignia roja), no convocable.
6. Baja por no pago + paga la deuda dentro del plazo → baja anulada automáticamente, vuelve a "Hábil".
7. Plazo vencido o reclamo rechazado → desvinculación firme + comprobante. El currículum nunca se borra.
8. Desvinculado con deuda puede pedir incorporación a otro club; ese club decide (ve aviso con el monto).
9. Botón "Simular paso del tiempo" (Perfil y pantallas de plazos) para adelantar días.

## Datos de ejemplo
3 clubes principales (Los Halcones: fútbol, básquetbol, vóleibol · Atlético Biobío: atletismo, rugby · Náutico Valparaíso:
remo, natación) + 4 "otros clubes de la red" usados como destino de transferencias y en estadísticas federadas.
Una federación por deporte, 2 asociaciones regionales (Biobío, Valparaíso), ~32 jugadores, apoderados con parentesco,
15 torneos, 6 meses de movimientos financieros, 10 proveedores.

## Criterios de aceptación
- Todas las pantallas existen y son alcanzables; nada roto; lo simulado lo avisa.
- Funciona en Safari iPhone, 375–430 px; cambios persisten; "Restablecer demo" en Perfil.
- Offline tras la primera carga. Recorrido de cada rol con Playwright (390×844 @3x), sin errores de consola; capturas en `/screenshots`.

## Verificación
Con `pip install playwright`, las pruebas del demo levantan solas una copia con `config.js` vacío (`tools/servidor_demo.py`). **Nunca correr `flujos.py` contra el sitio público**: registraría usuarios en la base real.
- `python tools/recorrido.py`: abre cada pantalla por rol a 390 × 844 @3x, revisa consola y desbordes, y guarda capturas en `/screenshots`.
- `python tools/flujos.py`: prueba con clics las reglas de negocio, cuentas, logo, moderación y modo sin conexión (115 comprobaciones) y el modo sin conexión.
- `python tools/probar_base.py`: aplica las migraciones en un Postgres local y prueba permisos por rol (253 comprobaciones).
- `python tools/flujos_real.py`: navegador → API emulada → Postgres, con cada usuario en un contexto separado (129 comprobaciones, recorre todas las pantallas de cada perfil). Auth y REST son emulados: no reemplaza probar contra el proyecto real.
Al cambiar archivos, subir `CACHE` en `sw.js`. El service worker usa primero la red: la caché es solo para abrir sin conexión.
