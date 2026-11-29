// Spanish / English text for the viewer. Spanish is the default; the choice is kept in this browser
// and mirrored in the person's preferences.
export const LANGS = ["es", "en"];
export const DEFAULT_LANG = "es";
const KEY = "pw.lang";

export const DICT = {
  es: {
    "nav.feedback": "Feedback",
    "feedback.title": "Tu feedback mejora la app",
    "feedback.intro":
      "Contanos qué te cuesta, qué falla o qué harías diferente. Podés enviar hasta 10 mensajes por día.",
    "feedback.form_title": "Compartir una idea o un problema",
    "feedback.message": "¿Qué te gustaría mejorar?",
    "feedback.privacy":
      "Solo vos y los operadores autorizados pueden leer tu mensaje. Una síntesis puede convertirse en un issue público. No incluyas contraseñas, datos sensibles ni datos de otras personas.",
    "feedback.length": "{count} / 5000 caracteres",
    "feedback.send": "Enviar feedback",
    "feedback.sending": "Enviando…",
    "feedback.quota": "{used} de 10 mensajes enviados hoy",
    "feedback.exhausted": "Ya enviaste los 10 mensajes de hoy",
    "feedback.reset": "El cupo se renueva el {time} (hora de Buenos Aires).",
    "feedback.history": "Mis mensajes",
    "feedback.history_help":
      "Seguí la revisión y los issues asociados a tus mensajes.",
    "feedback.empty":
      "Todavía no enviaste feedback. Tu primera idea puede ayudarnos a mejorar.",
    "feedback.reference": "Referencia: {id}",
    "feedback.updated": "Actualizado: {time} (Buenos Aires)",
    "feedback.details": "Ver referencia y actualización",
    "feedback.issue": "Issue #{number}",
    "feedback.issue_open": "abierto",
    "feedback.issue_closed": "cerrado",
    "feedback.previous": "Anteriores",
    "feedback.next": "Más mensajes",
    "feedback.loading": "Cargando tus mensajes…",
    "feedback.retry": "Reintentar",
    "feedback.load_error":
      "No pudimos cargar tu feedback. Revisá la conexión y reintentá.",
    "feedback.history_error":
      "Tu mensaje se guardó, pero no pudimos actualizar el historial. Reintentá la carga.",
    "feedback.send_error":
      "No pudimos confirmar el envío. Conservamos tu texto: reintentá para confirmar sin duplicarlo.",
    "feedback.limit_error":
      "Se alcanzó el límite diario. Conservamos tu texto para cuando se renueve el cupo.",
    "feedback.session_error":
      "Tu sesión terminó. Iniciá sesión de nuevo para enviar el mensaje.",
    "feedback.success": "Mensaje recibido. Referencia: {id}",
    "feedback.state.new": "Nuevo",
    "feedback.state.read": "Leído · sin decisión",
    "feedback.state.discarded": "Descartado",
    "feedback.state.planned": "Se va a abordar",
    "feedback.state.issue_created": "Issue creado",
    "feedback.state.completed": "Completado",

    "welcome.title": "Bienvenido a Property Watcher",
    "welcome.what":
      "Property Watcher revisa los sitios de las inmobiliarias de la lista compartida y te muestra solo las publicaciones que cumplen tus búsquedas: barrio, precio, superficie, ambientes y tipo de propiedad.",
    "welcome.shared":
      "La lista de sitios es de todos: cualquiera puede proponer una inmobiliaria nueva en «Proponer un sitio». Tus búsquedas, tus coincidencias, lo que marcás como vista o descartada y tus notas son solo tuyos.",
    "welcome.steps": "Cómo empezar",
    "welcome.step1": "Creá tu primera búsqueda (te lleva un minuto).",
    "welcome.step2":
      "Las coincidencias aparecen después de la próxima sincronización de la computadora que hace el rastreo.",
    "welcome.step3": "Si querés, activá el resumen por e-mail en Cuenta.",
    "welcome.cta": "Crear mi primera búsqueda",
    "welcome.help": "Cómo funciona",
    "start.title": "Tu primera búsqueda",
    "start.intro":
      "Contanos qué buscás. Todo es opcional salvo la operación: podés cambiarlo después en Búsquedas.",
    "start.presets": "Empezar desde un ejemplo",
    "start.preset.sale": "Departamentos en venta, hasta USD 120.000",
    "start.preset.nolocal": "Venta, sin locales ni cocheras",
    "start.preset.rent": "Alquiler, hasta ARS 1.200.000",
    "start.name": "Nombre de la búsqueda",
    "start.name.default": "Mi primera búsqueda",
    "start.operation": "Operación",
    "start.sale": "Venta",
    "start.rent": "Alquiler",
    "start.currency": "Moneda del precio",
    "start.price_min": "Precio mínimo",
    "start.price_max": "Precio máximo",
    "start.m2_min": "m² mínimos",
    "start.rooms_min": "Ambientes mínimos",
    "start.hoods": "Barrios (elegí uno o más; si no elegís ninguno, todos)",
    "start.hoods.filter": "Filtrar barrios",
    "start.hoods.none":
      "Todavía no hay barrios para elegir: el rastreo aún no cargó publicaciones.",
    "start.types": "Tipos de propiedad",
    "start.types.help":
      "Separados por coma; vacío = cualquiera. Un guion adelante excluye: «-Local, -Fondo de comercio».",
    "start.save": "Crear búsqueda",
    "start.err.number": "{label} tiene que ser un número.",
    "start.err.range": "El precio máximo no puede ser menor que el mínimo.",
    "start.err.save": "No se pudo guardar: {message}",
    "start.done.title": "Listo, tu búsqueda está creada",
    "start.done.body":
      "Las coincidencias aparecen después de la próxima sincronización. {synced}",
    "start.done.synced": "Última sincronización: {when}.",
    "start.done.never": "Todavía no hubo una sincronización.",
    "start.done.matches": "Ver mis coincidencias",
    "start.done.alerts":
      "Elegí cómo querés enterarte de las novedades en Cuenta.",
    "account.title": "Cuenta",
    "account.signed":
      "Sesión iniciada como {email}. Tu cuenta se administra en Zalonline.",
    "account.digest.title": "Resumen por e-mail",
    "account.digest.body":
      "Un e-mail por corrida a {email}, solo cuando hay algo nuevo que cumple tus búsquedas. Dice cuántas, nunca cuáles ni a qué precio. Desactivado por defecto.",
    "account.digest.on": "Quiero recibir el resumen",
    "account.digest.drops": "Incluir bajas de precio",
    "account.lang": "Idioma",
    "account.save": "Guardar",
    "account.saved.on":
      "Guardado. Recibirás un e-mail por corrida cuando haya novedades en tus búsquedas.",
    "account.saved.off": "Guardado. Sin e-mails.",
    "account.err": "No se pudo guardar: {message}",
    "account.howto": "Cómo funciona Property Watcher",
    "account.delete.title": "Borrar mis datos",
    "account.delete.body":
      "Borra todo lo que Property Watcher guarda sobre vos: tus búsquedas, tus coincidencias, lo que marcaste como visto o descartado, tus notas, tus feedbacks y tus preferencias. El contador diario de feedback se conserva hasta eliminar la cuenta. Los sitios que propusiste quedan para todos, pero sin tu nombre. No se puede deshacer. Tu cuenta sigue existiendo: se borra en Zalonline.",
    "account.delete.confirm": "Escribí {word} para confirmar",
    "account.delete.word": "BORRAR",
    "account.delete.button": "Borrar mis datos",
    "account.delete.done":
      "Listo: se borraron {searches} búsqueda(s), {triage} marca(s) o nota(s) y {matches} coincidencia(s).",
    "account.delete.owner":
      "Tus búsquedas y notas son una copia de las de la laptop: se borran allá, en la app local.",
    "banner.nosearch": "Todavía no tenés búsquedas, por eso nada coincide.",
    "banner.nosearch.cta": "Crear la primera",
  },
  en: {
    "nav.feedback": "Feedback",
    "feedback.title": "Your feedback improves the app",
    "feedback.intro":
      "Tell us what is difficult, what breaks or what you would change. You can send up to 10 messages a day.",
    "feedback.form_title": "Share an idea or a problem",
    "feedback.message": "What would you like to improve?",
    "feedback.privacy":
      "Only you and authorized operators can read your message. A summary may become a public issue. Do not include passwords, sensitive data or other people’s personal information.",
    "feedback.length": "{count} / 5000 characters",
    "feedback.send": "Send feedback",
    "feedback.sending": "Sending…",
    "feedback.quota": "{used} of 10 messages sent today",
    "feedback.exhausted": "You have sent all 10 messages today",
    "feedback.reset": "Your allowance resets on {time} (Buenos Aires time).",
    "feedback.history": "My messages",
    "feedback.history_help":
      "Follow the review and issues associated with your messages.",
    "feedback.empty": "No feedback yet. Your first idea can help us improve.",
    "feedback.reference": "Reference: {id}",
    "feedback.updated": "Updated: {time} (Buenos Aires)",
    "feedback.details": "View reference and update",
    "feedback.issue": "Issue #{number}",
    "feedback.issue_open": "open",
    "feedback.issue_closed": "closed",
    "feedback.previous": "Previous",
    "feedback.next": "More messages",
    "feedback.loading": "Loading your messages…",
    "feedback.retry": "Retry",
    "feedback.load_error":
      "We could not load your feedback. Check your connection and retry.",
    "feedback.history_error":
      "Your message was saved, but we could not refresh the history. Retry loading it.",
    "feedback.send_error":
      "We could not confirm delivery. Your text is kept: retry to confirm without duplicating it.",
    "feedback.limit_error":
      "The daily limit was reached. Your text is kept until the allowance resets.",
    "feedback.session_error":
      "Your session ended. Sign in again to send your message.",
    "feedback.success": "Message received. Reference: {id}",
    "feedback.state.new": "New",
    "feedback.state.read": "Read · undecided",
    "feedback.state.discarded": "Discarded",
    "feedback.state.planned": "Planned",
    "feedback.state.issue_created": "Issue created",
    "feedback.state.completed": "Completed",

    "welcome.title": "Welcome to Property Watcher",
    "welcome.what":
      "Property Watcher checks the agency sites on the shared list and shows you only the listings that fit your searches: neighborhood, price, size, rooms and type.",
    "welcome.shared":
      'The list of sites is everyone\'s: anyone can propose a new agency in "Add a site". Your searches, your matches, what you mark as seen or dismissed and your notes are yours alone.',
    "welcome.steps": "How to start",
    "welcome.step1": "Create your first search (it takes a minute).",
    "welcome.step2":
      "Matches appear after the next sync of the computer that does the crawling.",
    "welcome.step3": "If you like, turn on the e-mail digest in Account.",
    "welcome.cta": "Create my first search",
    "welcome.help": "How it works",
    "start.title": "Your first search",
    "start.intro":
      "Tell us what you are looking for. Everything is optional except the operation: you can change it later in Searches.",
    "start.presets": "Start from an example",
    "start.preset.sale": "Apartments for sale, up to USD 120,000",
    "start.preset.nolocal": "For sale, no shops or garages",
    "start.preset.rent": "For rent, up to ARS 1,200,000",
    "start.name": "Name of the search",
    "start.name.default": "My first search",
    "start.operation": "Operation",
    "start.sale": "Sale",
    "start.rent": "Rent",
    "start.currency": "Price currency",
    "start.price_min": "Minimum price",
    "start.price_max": "Maximum price",
    "start.m2_min": "Minimum m²",
    "start.rooms_min": "Minimum rooms",
    "start.hoods": "Neighborhoods (pick one or more; none = all)",
    "start.hoods.filter": "Filter neighborhoods",
    "start.hoods.none":
      "There are no neighborhoods to pick yet: the crawler has not loaded listings.",
    "start.types": "Property types",
    "start.types.help":
      'Comma-separated; blank = any. A minus in front excludes: "-Local, -Fondo de comercio".',
    "start.save": "Create search",
    "start.err.number": "{label} must be a number.",
    "start.err.range": "The maximum price cannot be below the minimum.",
    "start.err.save": "Could not save: {message}",
    "start.done.title": "Done, your search is created",
    "start.done.body": "Matches appear after the next sync. {synced}",
    "start.done.synced": "Last sync: {when}.",
    "start.done.never": "There has not been a sync yet.",
    "start.done.matches": "See my matches",
    "start.done.alerts": "Choose how you want to hear about news in Account.",
    "account.title": "Account",
    "account.signed":
      "Signed in as {email}. Your account itself is managed in Zalonline.",
    "account.digest.title": "E-mail digest",
    "account.digest.body":
      "One e-mail per run to {email}, only when something new matches your searches. It says how many, never which listings or prices. Off by default.",
    "account.digest.on": "Send me the digest",
    "account.digest.drops": "Include price drops",
    "account.lang": "Language",
    "account.save": "Save",
    "account.saved.on":
      "Saved. You will get one e-mail per run when something new matches your searches.",
    "account.saved.off": "Saved. No e-mails.",
    "account.err": "Couldn't save: {message}",
    "account.howto": "How Property Watcher works",
    "account.delete.title": "Delete my data",
    "account.delete.body":
      "Removes everything Property Watcher keeps about you: your searches, your matches, what you marked seen or dismissed, your notes, your feedback and your preferences. The daily feedback counter stays until account removal. Sites you suggested stay for everyone, without your name. This can't be undone. Your account itself stays: it is removed in Zalonline.",
    "account.delete.confirm": "Type {word} to confirm",
    "account.delete.word": "DELETE",
    "account.delete.button": "Delete my data",
    "account.delete.done":
      "Done: deleted {searches} search(es), {triage} seen/dismissed mark(s) or note(s) and {matches} match(es).",
    "account.delete.owner":
      "Your searches and notes are a copy of the laptop's: delete them there, in the local app.",
    "banner.nosearch": "You have no searches yet, so nothing matches.",
    "banner.nosearch.cta": "Create the first one",
  },
};

// The original onboarding dictionary remains above; these entries cover the rest of the viewer.
const VIEWER_DICT = {
  es: {
    "nav.matches": "Coincidencias",
    "nav.all": "Todas las publicaciones",
    "nav.searches": "Búsquedas",
    "nav.market": "Mercado",
    "map.title": "Mapa",
    "map.back": "← Todas las publicaciones",
    "map.open_map": "Ver en el mapa",
    "map.mine": "Solo mis coincidencias",
    "map.count":
      "{count} avisos con ubicación conocida. Tocá un punto para ver el aviso.",
    "map.empty":
      "Todavía no hay avisos con ubicación: la computadora las va ubicando en cada corrida.",
    "map.below": "Por debajo de lo esperado ({count})",
    "map.inside": "Dentro de lo esperado ({count})",
    "map.above": "Por encima de lo esperado ({count})",
    "map.none": "Sin estimación ({count})",
    "map.verdict.below": "Pide menos de lo esperado para el barrio.",
    "map.verdict.inside": "Pide lo esperado.",
    "map.verdict.above": "Pide más de lo esperado.",
    "map.verdict.none": "Sin estimación para este aviso.",
    "map.open": "Ver el aviso",
    "map.caveat":
      "Ubicación aproximada, según la dirección publicada. Mapa © colaboradores de OpenStreetMap: al verlo, OpenStreetMap recibe el área que mirás.",
    "map.unavailable": "No se pudo cargar el mapa.",
    "freshness.stale":
      "La computadora no sincroniza desde hace {hours} horas (última vez: {date}): los datos pueden estar desactualizados.",
    "health.column": "Salud de las corridas",
    "health.verdict.ok": "Bien",
    "health.verdict.suspect": "Dudosa",
    "health.verdict.failed": "Falló",
    "health.spark":
      "Avisos leídos en las últimas {n} corridas; la última, {last}.",
    "health.price": "precio {pct}",
    "health.outcome.anomaly": "Anomalía",
    "health.outcome.timed_out": "Cortada por tiempo",
    "health.outcome.incomplete": "Incompleta",
    "market.title": "Mercado",
    "market.sub":
      "Lo que muestran las inmobiliarias que seguimos, por barrio: departamentos, PH y casas en venta. Cada unidad cuenta una vez aunque la publiquen varias. Precios publicados, no de cierre.",
    "market.week": "Semana que terminó el {date}.",
    "market.barrio": "Barrio",
    "market.active": "En venta",
    "market.median": "USD/m² (mediana)",
    "market.range": "La mitad del medio",
    "market.change": "vs. 4 semanas antes",
    "market.new": "Nuevas",
    "market.removed": "Salieron",
    "market.cuts": "Bajaron de precio",
    "market.dom": "Días en venta (mediana)",
    "market.days": "{count} d",
    "market.rooms": "Ambientes",
    "market.rooms_all": "Todos",
    "market.rooms_n": "{n} amb.",
    "market.cuts_with_size": "{share} (baja mediana {size})",
    "comparables.title": "Avisos parecidos",
    "comparables.scope": "{barrio}, {rooms} ambientes, entre {lo} y {hi} m².",
    "comparables.median":
      "{count} avisos parecidos en venta; la mediana pide USD {median}/m².",
    "comparables.cheaper": "Este es más barato por m² que {n} de los {count}.",
    "comparables.cheapest":
      "Este es más barato por m² que todos los demás ({count}).",
    "comparables.few":
      "Hay solo {count} avisos parecidos: pocos para comparar.",
    "comparables.few_one": "Hay solo 1 aviso parecido: pocos para comparar.",
    "comparables.caveat":
      "Precios pedidos, no de cierre. Cada propiedad cuenta una vez aunque la publiquen varias inmobiliarias.",
    "market.legend":
      '"—": menos de 10 unidades, muy pocas para una mediana. Los días en venta cuentan las que siguen publicadas como que todavía no se vendieron.',
    "market.empty":
      "Todavía no hay índice: la computadora lo calcula una vez por día.",
    "nav.sites": "Sitios y corridas",
    "nav.requests": "Proponer un sitio",
    "nav.account": "Cuenta",
    "nav.menu": "Menú",
    "nav.main": "Navegación principal",
    "nav.lang_title": "Cambiar idioma",
    "nav.toggle_theme": "Cambiar entre tema claro y oscuro",
    "nav.theme_title": "Tema claro / oscuro",
    "nav.sign_out": "Cerrar sesión",
    "nav.back": "Volver a Zalonline",
    "shortcuts.title": "Atajos de teclado",
    "shortcuts.help": "Mostrar esta ayuda",
    "shortcuts.go_matches": "Ir a Coincidencias",
    "shortcuts.go_all": "Ir a Todos los avisos",
    "shortcuts.go_market": "Ir a Mercado",
    "shortcuts.go_searches": "Ir a Búsquedas",
    "shortcuts.go_sites": "Ir a Sitios y corridas",
    "shortcuts.go_account": "Ir a Cuenta",
    "shortcuts.close": "Cerrar",
    "app.loading": "Cargando…",
    "app.not_configured": "Sin configurar",
    "app.config_help":
      "config.js no tiene la URL ni la clave pública de Supabase. Configurá SUPABASE_URL y SUPABASE_ANON_KEY en el proyecto de Vercel y volvé a desplegar.",
    "app.sign_in": "Iniciar sesión",
    "app.sign_in_help":
      "Iniciá sesión para ver las publicaciones que encontró tu computadora.",
    "app.email": "Correo electrónico",
    "app.password": "Contraseña",
    "app.session_ended": "La sesión venció. Volvé a iniciar sesión.",
    "app.error": "Algo salió mal",
    "app.retry": "Intentar de nuevo",
    "app.skip": "Ir al contenido principal",
    "version.viewer": "Visor",
    "version.laptop": "computadora",
    "version.hosted": "servidor alojado",
    "version.unknown": "desconocida",
    "version.differs": "versiones distintas: actualizá la más antigua",
    "matches.title": "Coincidencias",
    "matches.summary_one":
      "{count} publicación coincide con tus búsquedas{dismissed}.",
    "matches.summary_many":
      "{count} publicaciones coinciden con tus búsquedas{dismissed}.",
    "matches.dismissed_count_one": ", {count} descartada",
    "matches.dismissed_count_many": ", {count} descartadas",
    "matches.sort": "Ordenar",
    "matches.sort_direction": "Dirección del orden",
    "matches.ascending": "Ascendente",
    "matches.descending": "Descendente",
    "matches.reverse_ascending": "Ascendente (invertir)",
    "matches.reverse_descending": "Descendente (invertir)",
    "matches.show": "Mostrar",
    "matches.open": "Activas ({count})",
    "matches.dismissed": "Descartadas ({count})",
    "matches.search": "Búsqueda",
    "matches.all_searches": "Todas las búsquedas",
    "matches.seen_group": "Publicaciones vistas",
    "matches.hide_seen": "Ocultar vistas ({count})",
    "matches.hide_seen_title":
      "Oculta las publicaciones que marcaste como vistas.",
    "matches.show_seen_title":
      "Mostrando solo las publicaciones no vistas. Activá para volver a mostrar las vistas.",
    "matches.since": "Desde tu última visita",
    "matches.new_one": "nueva",
    "matches.new_many": "nuevas",
    "matches.price_drop_one": "baja de precio",
    "matches.price_drop_many": "bajas de precio",
    "matches.show_all": "mostrar todas las coincidencias",
    "matches.show_changed": "mostrar solo estas",
    "matches.nothing_new": "No hay novedades desde tu última visita ({when}).",
    "matches.no_listings": "No hay publicaciones en esta vista.",
    "matches.none_yet":
      "Todavía no hay coincidencias. Van a aparecer después de la próxima sincronización de la computadora.",
    "matches.mark_seen": "Marcar {listing} como vista",
    "matches.restore": "Volver a mostrar en coincidencias",
    "matches.dismiss":
      "No me interesa: ocultar de las coincidencias activas (vuelve si baja el precio)",
    "matches.restore_button": "↺ Restaurar",
    "matches.dismiss_button": "✕ Descartar",
    "matches.restored": "Restaurada.",
    "matches.undo": "Deshacer",
    "matches.dismissed_toast":
      "Descartada. Vuelve a aparecer si baja el precio.",
    "matches.saved": "Guardado.",
    "matches.could_not_save": "No se pudo guardar: {message}",
    "matches.seen": "Vista",
    "matches.source": "Fuente ↗",
    "matches.also_at": "También en",
    "matches.also_at_title":
      "La misma propiedad publicada por otra inmobiliaria",
    "matches.new_badge": "NUEVA",
    "matches.reserved": "RESERVADA",
    "matches.dismissed_badge": "DESCARTADA",
    "matches.back_price_drop": "VOLVIÓ: BAJÓ EL PRECIO",
    "matches.up": "subió",
    "matches.down": "bajó",
    "matches.vs_area": "vs. la zona",
    "matches.area_title":
      "Mediana de la zona: USD {median}/m² en {count} publicaciones activas de {neighborhood}",
    "matches.first_seen": "vista por primera vez {when}",
    "listing.hood_inferred": "{name} (inferido por la cuadra)",
    "deal.estimate": "Precio estimado",
    "deal.range": "Rango estimado: {range}",
    "deal.below_short": "bajo lo estimado",
    "deal.above_short": "sobre lo estimado",
    "deal.below":
      "Pide {price}: por debajo del rango. Inusualmente barato: revisalo, un error de tipeo o una estafa se ven así.",
    "deal.above": "Pide {price}: por encima del rango.",
    "deal.inside": "Pide {price}: dentro del rango.",
    "deal.caveat":
      "Estimado sobre precios publicados (no de cierre), con un 80% de confianza.",
    "matches.below_only": "Bajo lo esperado ({count})",
    "matches.below_only_title":
      "Mostrar solo las unidades más baratas que casi todas las parecidas",
    "deal.flag_label": "Precio vs. parecidas",
    "deal.flag_value": "Por debajo de lo esperado",
    "deal.flag_short": "bajo lo esperado",
    "deal.flag_title": "Más barato que casi todas las unidades parecidas",
    "deal.flag":
      "Pide {price}: menos que casi todas las unidades parecidas. Revisalo: un error de tipeo o una estafa se ven así.",
    "deal.flag_caveat":
      "Señal del modelo de valuación sobre precios publicados. Todavía no es lo bastante preciso para mostrar un precio estimado.",
    "matches.relisted_badge": "REPUBLICADA",
    "matches.relisted_title":
      "La inmobiliaria la había publicado antes con otro aviso: el contador de días se reinició, el nuestro no.",
    "matches.on_market": "en el mercado desde {when}",
    "listing.market_since": "en el mercado desde el {date} (con otros avisos)",
    "matches.converted": "Precio en ARS; conversión aproximada a USD.",
    "freshness.last":
      "Última sincronización de la computadora: {when} ({date}).",
    "freshness.never": "La computadora todavía no sincronizó.",
    "sort.cost_m2": "Costo/m²",
    "sort.price": "Precio",
    "sort.newest": "Primera publicación",
    "sort.vs_area": "Más barata que la zona",
    "sort.m2": "m²",
    "sort.rooms": "Ambientes",
    "sort.neighborhood": "Barrio",
    "sort.address": "Dirección",
    "sort.site": "Sitio",
    "all.title": "Todas las publicaciones",
    "all.summary_one":
      "{count} publicación activa, coincida o no con una búsqueda. Una publicación sin barrio no puede coincidir con un filtro de barrio: elegí «Sin barrio» para revisarla.",
    "all.summary_many":
      "{count} publicaciones activas, coincidan o no con una búsqueda. Una publicación sin barrio no puede coincidir con un filtro de barrio: elegí «Sin barrio» para revisarla.",
    "all.neighborhood": "Barrio",
    "all.site": "Sitio",
    "all.matches_search": "Coincide con una búsqueda",
    "all.any": "Cualquiera",
    "all.no_neighborhood": "Sin barrio · {count}",
    "all.none": "ninguno",
    "all.no_neighborhood_title":
      "La publicación no tiene barrio, así que no puede coincidir con un filtro de barrio.",
    "all.property": "Propiedad",
    "all.address": "Dirección",
    "all.price": "Precio (USD)",
    "all.cost_m2": "Costo/m²",
    "all.rooms": "Ambientes",
    "all.first_seen": "Primera publicación",
    "all.matches": "Coincide",
    "all.yes": "sí",
    "all.no": "no",
    "all.reserved": "RESERVADA",
    "all.direction": "Dirección",
    "all.per_page": "Por página",
    "all.range": "Mostrando {first}–{last} de {total}.",
    "all.page": "Página {page} de {pages}",
    "all.pagination": "Paginación",
    "all.previous": "‹ Anterior",
    "all.next": "Siguiente ›",
    "all.no_page": "No hay publicaciones en esta página.",
    "all.no_filter_results": "No hay publicaciones con estos filtros.",
    "all.empty": "Todavía no hay publicaciones activas.",
    "all.back_first": "Volver a la página 1",
    "listing.title_fallback": "Publicación",
    "listing.not_found": "No se encontró la publicación",
    "listing.not_synced": "Puede que todavía no se haya sincronizado.",
    "listing.back_matches": "← Coincidencias",
    "listing.view_source": "Ver en el sitio ↗",
    "listing.current_price": "Precio actual",
    "listing.cost_m2": "Costo por m²",
    "listing.fact.title": "Datos de la publicación",
    "listing.fact.provenance": "Cómo se obtuvieron estos datos",
    "listing.fact.group.costs": "Costos y superficies",
    "listing.fact.group.property": "Características",
    "listing.fact.group.amenities": "Comodidades y servicios",
    "listing.fact.source.structured": "Dato estructurado del sitio",
    "listing.fact.source.description": "Texto de la publicación",
    "listing.fact.expensas": "Expensas",
    "listing.fact.age": "Antigüedad",
    "listing.fact.new": "A estrenar",
    "listing.fact.garage": "Cochera",
    "listing.fact.balcony": "Balcón",
    "listing.fact.terrace": "Terraza",
    "listing.fact.floor": "Piso",
    "listing.fact.disposition": "Disposición",
    "listing.fact.orientation": "Orientación",
    "listing.fact.credit": "Apto crédito",
    "listing.fact.amenities": "Amenities",
    "listing.fact.bathrooms": "Baños",
    "listing.fact.covered": "Superficie cubierta",
    "listing.fact.total": "Superficie total",
    "listing.fact.age_one": "{count} año",
    "listing.fact.age_many": "{count} años",
    "listing.fact.bathrooms_one": "{count} baño",
    "listing.fact.bathrooms_many": "{count} baños",
    "listing.fact.new_yes": "Sí, a estrenar",
    "listing.fact.new_no": "No es a estrenar",
    "listing.fact.garage_yes": "Con cochera",
    "listing.fact.garage_no": "Sin cochera",
    "listing.fact.balcony_yes": "Con balcón",
    "listing.fact.balcony_no": "Sin balcón",
    "listing.fact.terrace_yes": "Con terraza",
    "listing.fact.terrace_no": "Sin terraza",
    "listing.fact.credit_yes": "Apto crédito",
    "listing.fact.credit_no": "No apto crédito",
    "listing.fact.no_amenities": "Sin amenities declarados",
    "listing.fact.orientation_value": "{value}",
    "listing.fact.disposition.front": "Frente",
    "listing.fact.disposition.rear": "Contrafrente",
    "listing.fact.disposition.interior": "Interno",
    "listing.fact.disposition.side": "Lateral",
    "listing.fact.amenity.air_conditioning": "Aire acondicionado",
    "listing.fact.amenity.elevator": "Ascensor",
    "listing.fact.amenity.gym": "Gimnasio",
    "listing.fact.amenity.grill": "Parrilla",
    "listing.fact.amenity.heating": "Calefacción",
    "listing.fact.amenity.jacuzzi": "Jacuzzi",
    "listing.fact.amenity.laundry": "Lavadero",
    "listing.fact.amenity.playroom": "Sala de juegos",
    "listing.fact.amenity.pool": "Pileta",
    "listing.fact.amenity.quincho": "Quincho",
    "listing.fact.amenity.sauna": "Sauna",
    "listing.fact.amenity.security_24h": "Seguridad 24 h",
    "listing.fact.amenity.solarium": "Solárium",
    "listing.fact.amenity.sports_court": "Cancha deportiva",
    "listing.fact.amenity.sum": "SUM",
    "listing.converted": "≈ USD {price} (conversión aproximada)",
    "listing.surface_rooms": "{m2} m² {surface}{rooms}",
    "listing.rooms_suffix": " · {count} ambientes",
    "listing.change": "Cambio desde la primera publicación",
    "listing.price_change_one": "{count} cambio de precio",
    "listing.price_change_many": "{count} cambios de precio",
    "listing.on_market": "En el mercado",
    "listing.days_one": "{count} día",
    "listing.days_many": "{count} días",
    "listing.first_seen": "primera publicación {date}",
    "listing.notes": "Tus notas",
    "listing.notes_privacy":
      "Solo vos podés leer tus notas. No incluyas datos personales (teléfonos, documentos).",
    "listing.note_placeholder":
      "Por ejemplo: llamé a la inmobiliaria; no tiene balcón; visitar el sábado a las 11.",
    "listing.save_note": "Guardar nota",
    "listing.note_saved": "Nota guardada.",
    "listing.note_sync":
      "Se sincroniza con tu computadora en la próxima corrida.",
    "listing.price_history": "Historial de precios",
    "listing.date": "Fecha",
    "listing.price": "Precio",
    "listing.change_short": "Cambio",
    "listing.first_point": "primera publicación",
    "listing.no_history": "Todavía no hay historial de precios.",
    "cost.title": "Costo total",
    "cost.total": "Precio más gastos de compra: {range}.",
    "cost.stamp": "Sellos (mitad comprador): {range}.",
    "cost.commission": "Comisión inmobiliaria con IVA (3–4%): {range}.",
    "cost.notary": "Escribano, certificados e inscripción (1,5–3%): {range}.",
    "cost.loan_title": "Crédito UVA",
    "cost.loan":
      "Préstamo de {loan} ({pct}% del precio) a {years} años, TNA {tna}%.",
    "cost.payment": "Primera cuota: {usd} (≈ {ars}); en pesos sigue a la UVA.",
    "cost.loan_uva":
      "Préstamo de {loan} (≈ {uva} UVA; {pct}% del precio) a {years} años, TNA {tna}%.",
    "cost.payment_uva":
      "Primera cuota: {usd} (≈ {ars}, {uva} UVA); la cuota en UVA es fija y en pesos sigue a la UVA.",
    "cost.caveat_uva": "UVA de ARS {uva} del {date} (BCRA).",
    "cost.payment_usd": "Primera cuota: {usd}; en pesos sigue a la UVA.",
    "cost.monthly": "Cuota más expensas: {ars} por mes.",
    "cost.cash": "Efectivo necesario (anticipo más gastos): {range}.",
    "cost.min_income":
      "Ingreso que pide el banco (cuota hasta el {ratio}%): {ars}.",
    "cost.income_ok": "Con tu ingreso, la cuota es el {share}%: entra.",
    "cost.income_over":
      "Con tu ingreso, la cuota es el {share}%: supera lo que suele aceptar un banco.",
    "cost.credit_yes": "La publicación lo marca apto crédito.",
    "cost.credit_no": "La publicación dice que no es apto crédito.",
    "cost.assumptions": "Ajustar supuestos",
    "cost.field.loan_pct": "Préstamo (% del precio)",
    "cost.field.years": "Plazo (años)",
    "cost.field.tna": "TNA (%)",
    "cost.field.income": "Ingreso mensual del hogar (ARS)",
    "cost.field.single_home":
      "Es mi vivienda única (exenta de sellos hasta el tope)",
    "cost.caveat_rate":
      "Estimación, no una oferta. Pesos al dólar MEP de {rate} del {date}. Sellos: Código Fiscal CABA (2,7% hasta ARS 226,1 M, 3,5% arriba); comisión: tope del 4% para el comprador (Ley 2340).",
    "cost.caveat_no_rate":
      "Estimación, no una oferta. Sin cotización del dólar todavía: los sellos van de exento a la alícuota más alta. Comisión: tope del 4% para el comprador (Ley 2340).",
    "places.title": "Cerca de acá",
    "places.subte": "Subte {name}: a {dist}.",
    "places.subte_plain": "Subte: a {dist}.",
    "places.tren": "Tren, estación {name}: a {dist}.",
    "places.tren_plain": "Tren: a {dist}.",
    "places.metrobus": "Metrobús: parada a {dist}.",
    "places.metrobus_plain": "Metrobús: parada a {dist}.",
    "places.park": "Parque o plaza de {ha} ha ({name}): a {dist}.",
    "places.park_plain": "Parque o plaza ({name}): a {dist}.",
    "places.caveat":
      "Distancia en línea recta desde la ubicación del aviso, no un recorrido a pie. Datos abiertos de la Ciudad de Buenos Aires (CC BY 2.5 AR).",
    "negotiation.title": "Negociación",
    "negotiation.market_below_q1":
      "Su USD/m² pedido está entre el 25% más barato de los avisos de {barrio} esta semana ({units} unidades).",
    "negotiation.market_q1_median":
      "Su USD/m² pedido está por debajo de la mediana de {barrio} esta semana ({units} unidades).",
    "negotiation.market_median_q3":
      "Su USD/m² pedido está por encima de la mediana de {barrio} esta semana ({units} unidades), sin llegar al 25% más caro.",
    "negotiation.market_above_q3":
      "Su USD/m² pedido está entre el 25% más caro de los avisos de {barrio} esta semana ({units} unidades).",
    "negotiation.agency":
      "{agency} bajó el precio en {share} de sus {count} avisos.",
    "negotiation.agency_cuts":
      "Cuando baja, la primera baja suele llegar a los {days} días y la variación total mediana es {pct}.",
    "negotiation.cuts_none": "No bajó de precio desde que lo vemos.",
    "negotiation.cuts_one":
      "Bajó 1 vez: {pct} desde el primer precio que vimos.",
    "negotiation.cuts_many":
      "Bajó {count} veces: {pct} desde el primer precio que vimos.",
    "negotiation.last_cut_today": "La última baja fue hoy.",
    "negotiation.last_cut_one": "La última baja fue hace 1 día.",
    "negotiation.last_cut_many": "La última baja fue hace {count} días.",
    "negotiation.first_cut":
      "La primera baja llegó a los {count} días de publicado.",
    "negotiation.raises_one": "Subió 1 vez.",
    "negotiation.raises_many": "Subió {count} veces.",
    "negotiation.relisted":
      "Se volvió a publicar: los días en el mercado cuentan desde la primera vez que apareció.",
    "negotiation.caveat":
      "Son hechos del historial publicado, no una predicción: no dicen cuánto aceptaría quien vende.",
    "chart.aria":
      "Precio a lo largo del tiempo, de {from} a {to}. Los valores están en la tabla de abajo.",
    "chart.caption":
      "Precio publicado en {currency}. El eje no empieza en cero.",
    "sites.title": "Sitios y corridas",
    "sites.site": "Sitio",
    "sites.platform": "Plataforma",
    "sites.status": "Estado",
    "sites.last_run": "Última corrida",
    "sites.last_success": "Último éxito",
    "sites.paused": "pausado",
    "sites.on": "activo",
    "sites.off": "inactivo",
    "sites.recent_runs": "Corridas recientes",
    "sites.started": "Inicio",
    "sites.trigger": "Origen",
    "sites.summary": "Resumen",
    "sites.no_runs": "Todavía no hay corridas sincronizadas.",
    "sites.open_host": "Abrir {host} en una pestaña nueva",
    "sites.paused_notice":
      "⚠ {site} está pausado (anomalía al leer publicaciones). {note}",
    "sites.replacement_wait":
      "La computadora va a buscar una configuración de reemplazo en la próxima corrida.",
    "sites.replacement_found_one":
      "Se generó una configuración de reemplazo: encuentra {listings} publicación ({priced} con precio){known}{incomplete}.",
    "sites.replacement_found_many":
      "Se generó una configuración de reemplazo: encuentra {listings} publicaciones ({priced} con precio){known}{incomplete}.",
    "sites.including_known":
      ", incluidas {found} de las {known} que ya estaban guardadas",
    "sites.incomplete": "; la paginación parece incompleta",
    "sites.decision_done":
      "{decision}: se aplica en la próxima corrida de la computadora.",
    "sites.apply": "Aplicar y reanudar",
    "sites.dismiss": "Descartar",
    "sites.undo": "Deshacer",
    "sites.approved": "Aprobado",
    "sites.rejected": "Rechazado",
    "run.title": "Ejecutar ahora",
    "run.explanation":
      "Pedile a tu computadora que haga una corrida completa: aplique tus cambios de búsqueda, revise los sitios propuestos, rastree y publique los resultados acá. La corrida actualiza los datos de todos; por eso solo pueden pedirla los administradores y deben pasar 5 minutos entre corridas.",
    "run.never_seen":
      "La computadora nunca consultó si había pedidos de corrida. Configurá el proceso programado (scheduled_poll.bat; consultá el manual).",
    "run.last_seen": "La computadora consultó {when}.",
    "run.asleep":
      "Puede estar apagada o suspendida; el pedido queda pendiente hasta que vuelva.",
    "run.working": "La computadora está procesando el pedido.",
    "run.none": "Todavía no se pidió ninguna corrida.",
    "run.requested_by_you": " (pedido por vos)",
    "run.requested_by_admin": " (pedido por otro administrador)",
    "run.pending": "Pedido{asker}. Esperando que la computadora lo procese…",
    "run.running": "En curso en la computadora desde {when}{asker}…",
    "run.done": "Última corrida terminada {when}{asker}: {result}",
    "run.failed": "Última corrida fallida {when}{asker}: {result}",
    "run.request": "Pedir una corrida",
    "run.requested": "Corrida pedida",
    "run.cancel": "Cancelar",
    "run.request_success":
      "Pedido recibido. Tu computadora lo inicia en unos minutos.",
    "run.already_open": "Ya hay una corrida pendiente o en curso.",
    "run.too_soon":
      "Se pidió o terminó una corrida hace poco. Volvé a intentar en unos minutos.",
    "run.next_at": "Se puede pedir la próxima corrida a las {time}.",
    "run.freshness":
      "La computadora lleva más de {minutes} minutos sin consultar.",
    "requests.title": "Proponer un sitio",
    "requests.watch_title": "Seguir un sitio nuevo",
    "requests.watch_help":
      "En la próxima corrida, tu computadora detecta la plataforma del sitio (o prepara una configuración si no la conoce), intenta leer publicaciones y lo activa si supera los controles de calidad. Si el resultado no es concluyente, queda pendiente para que lo revises, junto con los sitios que la computadora no pudo clasificar.",
    "requests.homepage": "Página principal de la inmobiliaria",
    "requests.note": "Nota",
    "requests.note_placeholder": "Opcional; por ejemplo: vi un PH en Coghlan",
    "requests.request": "Proponer",
    "requests.import_title": "Importar lista pública de inmobiliarias",
    "requests.import_help":
      "Busca el archivo agencies.txt más reciente en tu repositorio público de GitHub y agrega solo las URL que el visor todavía no conoce. La computadora las revisa en su próxima corrida; esta página no las rastrea.",
    "requests.import_button": "Importar lista pública",
    "requests.list_title": "Pedidos",
    "requests.site": "Sitio",
    "requests.added": "Agregado",
    "requests.status": "Estado",
    "requests.result": "Resultado",
    "requests.empty": "Todavía no hay pedidos.",
    "requests.status.pending": "esperando a la computadora",
    "requests.status.processing": "en revisión",
    "requests.status.onboarded": "ya se rastrea",
    "requests.status.needs_review": "necesita revisión",
    "requests.status.rejected": "no se puede rastrear",
    "requests.status.error": "error",
    "requests.found_roster":
      "Encontrado por el rastreo de inmobiliarias de la computadora",
    "requests.by_you": "Pedido por vos",
    "requests.withdraw": "Retirar",
    "requests.waiting_owner":
      "Esperando la revisión de la persona administradora.",
    "requests.approved_next":
      "Aprobado: se agrega en la próxima corrida de la computadora.",
    "requests.rejected_next":
      "Rechazado: se aplica en la próxima corrida de la computadora.",
    "requests.undo": "Deshacer",
    "requests.approve": "✓ Aprobar",
    "requests.reject": "✕ Rechazar",
    "requests.open_host": "Abrir sitio",
    "requests.invalid_url":
      "La dirección no parece válida. Usá una dirección web http o https, sin usuario ni contraseña.",
    "requests.already_tracked": "Ya se está siguiendo: {site}.",
    "requests.already_requested": "Ya se propuso y está esperando revisión.",
    "requests.submitted":
      "Pedido enviado. Tu computadora lo revisa en la próxima corrida.",
    "requests.duplicate":
      "Alguien ya propuso este sitio y todavía está en revisión.",
    "requests.plain_url":
      "Usá una dirección web simple: http o https, sin usuario ni contraseña y con el puerto predeterminado.",
    "requests.importing": "Importando…",
    "requests.fetching": "Buscando la última lista pública de inmobiliarias…",
    "requests.http_error": "GitHub respondió con el estado HTTP {status}.",
    "requests.list_too_large":
      "La lista pública supera el máximo permitido de 1 MB.",
    "requests.no_usable":
      "No se encontraron URL válidas. Se ignoraron {count} {line} inválidas. Revisá que agencies.txt tenga un sitio inmobiliario HTTP(S) por línea.",
    "requests.list_empty":
      "La lista pública está vacía; todavía no hay direcciones para agregar.",
    "requests.no_new":
      "No hay URL nuevas para agregar. {skipped} ya aparecen en los sitios o pedidos; se ignoraron {duplicates} {duplicate_line} repetidas y {invalid} {invalid_line} inválidas.",
    "requests.queueing": "Agregando URL nuevas: {queued} de {total}…",
    "requests.queued":
      "Se agregaron {queued} URL. Se omitieron {skipped} ya conocidas o propuestas; se ignoraron {duplicates} {duplicate_line} repetidas y {invalid} {invalid_line} inválidas. La computadora las revisa en la próxima corrida.",
    "requests.partial":
      "Se agregaron {queued} de {total} URL nuevas antes de detener la importación ({message}). Podés reintentar; los sitios y pedidos existentes se van a omitir.",
    "requests.import_failed":
      "No se pudo importar ({message}). No se confirmó ningún pedido nuevo; podés reintentar.",
    "requests.retry": "Reintentar",
    "requests.could_not_save": "No se pudo guardar: {message}",
    "searches.title": "Búsquedas",
    "searches.description":
      "Una publicación coincide si cumple al menos una búsqueda activa. Tu computadora aplica los cambios y vuelve a calcular las coincidencias en la próxima sincronización.",
    "searches.name": "Nombre",
    "searches.operation": "Operación",
    "searches.currency": "Moneda del precio",
    "searches.sale": "Venta",
    "searches.rent": "Alquiler",
    "searches.price_min": "Precio mínimo",
    "searches.price_max": "Precio máximo",
    "searches.m2_min": "m² mínimos",
    "searches.m2_max": "m² máximos",
    "searches.rooms_min": "Ambientes mínimos",
    "searches.rooms_max": "Ambientes máximos",
    "searches.neighborhoods":
      "Barrios (separados por coma; por ejemplo, Villa Urquiza, Belgrano)",
    "searches.types":
      "Tipos de propiedad (separados por coma; vacío = cualquiera; anteponer - para excluir, por ejemplo -Local, -Fondo de comercio)",
    "searches.save": "Guardar",
    "searches.saved":
      "Guardado. Tu computadora aplica los cambios y recalcula las coincidencias en la próxima sincronización.",
    "searches.delete": "Eliminar",
    "searches.delete_confirm": "¿Eliminar la búsqueda «{name}»?",
    "searches.deleted":
      "Eliminada. Tu computadora la quita en la próxima sincronización.",
    "searches.enabled": "Activa",
    "searches.default_name": "Mi búsqueda",
    "searches.new_name": "Nueva búsqueda",
    "searches.add": "Agregar búsqueda",
    "searches.added": "Agregada (inactiva). Configurala, activala y guardá.",
    "searches.maximum":
      "Llegaste al máximo de {count} búsquedas. Eliminá una para agregar otra.",
    "searches.add_error": "No se pudo agregar: {message}",
    "searches.save_error": "No se pudo guardar: {message}",
    "searches.delete_error": "No se pudo eliminar: {message}",
    "searches.price_error":
      "El máximo de {label} no puede ser menor que el mínimo.",
    "searches.number_error":
      "{label} tiene que ser un número{whole}, igual o mayor que cero.",
    "searches.whole": " entero",
    "searches.price_group": "precio",
    "searches.rooms_group": "ambientes",
    "footer.copy":
      "Visor privado · los datos se sincronizan desde la computadora · los enlaces abren las publicaciones originales.",
    "common.no_address": "Sin dirección",
    "matches.new_since_visit_one": "{count} nueva desde tu última visita",
    "matches.new_since_visit_many": "{count} nuevas desde tu última visita",
    "matches.reverse_hint": "Cambiar el sentido del orden",
    "matches.listing_one": "publicación",
    "matches.listing_many": "publicaciones",
    "matches.rooms": "{count} ambientes",
    "all.m2": "m²",
    "all.listing_one": "publicación",
    "all.listing_many": "publicaciones",
    "listing.surface.total": "totales",
    "listing.surface.covered": "cubiertos",
    "listing.surface.land": "terreno",
    "listing.surface.unknown": "superficie",
    "sites.trigger.scheduled": "programada",
    "sites.trigger.manual": "manual",
    "sites.trigger.cli": "línea de comandos",
    "sites.run_status.running": "en curso",
    "sites.run_status.ok": "correcta",
    "sites.run_status.partial": "parcial",
    "sites.run_status.failed": "fallida",
    "run.done_default": "sin detalles",
    "run.failed_default": "sin detalles",
    "run.could_not_request": "No se pudo pedir la corrida: {message}",
    "run.could_not_cancel": "No se pudo cancelar: {message}",
    "requests.actions": "Acciones",
    "requests.could_not_request": "No se pudo enviar el pedido: {message}",
    "requests.line_one": "línea",
    "requests.line_many": "líneas",
    "time.never": "nunca",
    "time.now": "ahora",
    "msg.checked":
      "{site}: {seen} {seen_word}, {new} {new_word}, {changes} {changes_word}",
    "msg.checked.seen_one": "publicación revisada",
    "msg.checked.seen_many": "publicaciones revisadas",
    "msg.checked.new_one": "nueva",
    "msg.checked.new_many": "nuevas",
    "msg.checked.changes_one": "cambio de precio",
    "msg.checked.changes_many": "cambios de precio",
    "msg.skipped": "{site}: omitido (ya estaba pausado)",
    "msg.anomaly": "{site}: anomalía al leer publicaciones, pausado",
    "msg.failed": "{site}: falló ({error})",
    "msg.timed_out": "{site}: tiempo agotado a los {secs}s (sin bajas)",
    "msg.incomplete": " (incompleto)",
    "msg.run_failed": "La corrida falló: {error}",
    "msg.no_sites": "Corrida completada (sin sitios activos).",
    "msg.no_price":
      "{without} de {total} tarjetas sin precio: ¿cambió el sitio?",
    "msg.paused_review": " En pausa hasta revisarlo.",
    "time.minutes": "hace {count} min",
    "time.hours": "hace {count} h",
    "time.days_one": "hace {count} día",
    "time.days_many": "hace {count} días",
  },
  en: {
    "nav.matches": "Matches",
    "nav.all": "All listings",
    "nav.searches": "Searches",
    "nav.market": "Market",
    "map.title": "Map",
    "map.back": "← All listings",
    "map.open_map": "View on the map",
    "map.mine": "Only my matches",
    "map.count":
      "{count} listings with a known location. Tap a point to see the listing.",
    "map.empty":
      "No listing has a location yet: the laptop locates them on each run.",
    "map.below": "Below expected ({count})",
    "map.inside": "Within expected ({count})",
    "map.above": "Above expected ({count})",
    "map.none": "No estimate ({count})",
    "map.verdict.below": "Asks less than expected for the barrio.",
    "map.verdict.inside": "Asks what is expected.",
    "map.verdict.above": "Asks more than expected.",
    "map.verdict.none": "No estimate for this listing.",
    "map.open": "Open the listing",
    "map.caveat":
      "Approximate location, from the published address. Map © OpenStreetMap contributors: viewing it tells OpenStreetMap which area you look at.",
    "map.unavailable": "The map could not be loaded.",
    "freshness.stale":
      "The laptop has not synced for {hours} hours (last time: {date}): the data may be out of date.",
    "health.column": "Run health",
    "health.verdict.ok": "Good",
    "health.verdict.suspect": "Doubtful",
    "health.verdict.failed": "Failed",
    "health.spark": "Listings read in the last {n} runs; the latest, {last}.",
    "health.price": "price {pct}",
    "health.outcome.anomaly": "Anomaly",
    "health.outcome.timed_out": "Timed out",
    "health.outcome.incomplete": "Incomplete",
    "market.title": "Market",
    "market.sub":
      "What the agencies we follow show, per barrio: flats, PHs and houses for sale. Each unit counts once even when several agencies list it. Asking prices, not closing prices.",
    "market.week": "Week ending {date}.",
    "market.barrio": "Barrio",
    "market.active": "For sale",
    "market.median": "USD/m² (median)",
    "market.range": "Middle half",
    "market.change": "vs. 4 weeks before",
    "market.new": "New",
    "market.removed": "Left",
    "market.cuts": "Price cut",
    "market.dom": "Days for sale (median)",
    "market.days": "{count} d",
    "market.rooms": "Rooms",
    "market.rooms_all": "All",
    "market.rooms_n": "{n} rooms",
    "market.cuts_with_size": "{share} (median cut {size})",
    "comparables.title": "Similar listings",
    "comparables.scope": "{barrio}, {rooms} rooms, {lo} to {hi} m².",
    "comparables.median":
      "{count} similar listings for sale; the median asks USD {median}/m².",
    "comparables.cheaper":
      "This one is cheaper per m² than {n} of the {count}.",
    "comparables.cheapest":
      "This one is cheaper per m² than all the others ({count}).",
    "comparables.few": "Only {count} similar listings: too few to compare.",
    "comparables.few_one": "Only 1 similar listing: too few to compare.",
    "comparables.caveat":
      "Asking prices, not closing prices. Each property counts once even when several agencies list it.",
    "market.legend":
      '"—": fewer than 10 units, too few for a median. Days for sale count the ones still listed as not sold yet.',
    "market.empty": "No index yet: the laptop computes it once a day.",
    "nav.sites": "Sites & runs",
    "nav.requests": "Add a site",
    "nav.account": "Account",
    "nav.menu": "Menu",
    "nav.main": "Main navigation",
    "nav.lang_title": "Change language",
    "nav.toggle_theme": "Toggle light / dark theme",
    "nav.theme_title": "Light / dark",
    "nav.sign_out": "Sign out",
    "nav.back": "Back to Zalonline",
    "shortcuts.title": "Keyboard shortcuts",
    "shortcuts.help": "Show this help",
    "shortcuts.go_matches": "Go to Matches",
    "shortcuts.go_all": "Go to All listings",
    "shortcuts.go_market": "Go to Market",
    "shortcuts.go_searches": "Go to Searches",
    "shortcuts.go_sites": "Go to Sites & runs",
    "shortcuts.go_account": "Go to Account",
    "shortcuts.close": "Close",
    "app.loading": "Loading…",
    "app.not_configured": "Not configured",
    "app.config_help":
      "config.js has no Supabase URL / anon key. Set SUPABASE_URL and SUPABASE_ANON_KEY in the Vercel project and redeploy.",
    "app.sign_in": "Sign in",
    "app.sign_in_help": "Sign in to browse the listings your laptop found.",
    "app.email": "E-mail",
    "app.password": "Password",
    "app.session_ended": "Your session ended. Please sign in again.",
    "app.error": "Something went wrong",
    "app.retry": "Try again",
    "app.skip": "Skip to main content",
    "version.viewer": "Viewer",
    "version.laptop": "laptop",
    "version.hosted": "hosted runner",
    "version.unknown": "unknown",
    "version.differs": "different versions: update the older one",
    "matches.title": "Matches",
    "matches.summary_one": "{count} listing matches your searches{dismissed}.",
    "matches.summary_many": "{count} listings match your searches{dismissed}.",
    "matches.dismissed_count_one": ", {count} dismissed",
    "matches.dismissed_count_many": ", {count} dismissed",
    "matches.sort": "Sort",
    "matches.sort_direction": "Sort direction",
    "matches.ascending": "Ascending",
    "matches.descending": "Descending",
    "matches.reverse_ascending": "Ascending (click to reverse)",
    "matches.reverse_descending": "Descending (click to reverse)",
    "matches.show": "Show",
    "matches.open": "Open ({count})",
    "matches.dismissed": "Dismissed ({count})",
    "matches.search": "Search",
    "matches.all_searches": "All searches",
    "matches.seen_group": "Seen listings",
    "matches.hide_seen": "Hide seen ({count})",
    "matches.hide_seen_title": "Hide listings you have marked as seen.",
    "matches.show_seen_title":
      "Showing only unseen listings. Click to show seen ones again.",
    "matches.since": "Since your last visit",
    "matches.new_one": "new",
    "matches.new_many": "new",
    "matches.price_drop_one": "price drop",
    "matches.price_drop_many": "price drops",
    "matches.show_all": "show all matches",
    "matches.show_changed": "show only these",
    "matches.nothing_new": "Nothing new since your last visit ({when}).",
    "matches.no_listings": "No listings in this view.",
    "matches.none_yet":
      "No matches yet. They appear here after the laptop's next sync.",
    "matches.mark_seen": "Mark {listing} as seen",
    "matches.restore": "Back to open matches",
    "matches.dismiss":
      "Not interested: hide from open matches (comes back if the price drops)",
    "matches.restore_button": "↺ Restore",
    "matches.dismiss_button": "✕ Dismiss",
    "matches.restored": "Restored.",
    "matches.undo": "Undo",
    "matches.dismissed_toast": "Dismissed. It comes back if the price drops.",
    "matches.saved": "Saved.",
    "matches.could_not_save": "Couldn't save: {message}",
    "matches.seen": "Seen",
    "matches.source": "Source ↗",
    "matches.also_at": "Also at",
    "matches.also_at_title": "The same property published by another agency",
    "matches.new_badge": "NEW",
    "matches.reserved": "RESERVED",
    "matches.dismissed_badge": "DISMISSED",
    "matches.back_price_drop": "BACK: PRICE DROPPED",
    "matches.up": "up",
    "matches.down": "down",
    "matches.vs_area": "vs area",
    "matches.area_title":
      "Area median USD {median}/m² across {count} active listings in {neighborhood}",
    "matches.first_seen": "first seen {when}",
    "listing.hood_inferred": "{name} (inferred from the block)",
    "deal.estimate": "Estimated price",
    "deal.range": "Estimated range: {range}",
    "deal.below_short": "below estimate",
    "deal.above_short": "above estimate",
    "deal.below":
      "Asking {price}: below the range. Unusually cheap: check it, a typo or a scam looks like this.",
    "deal.above": "Asking {price}: above the range.",
    "deal.inside": "Asking {price}: within the range.",
    "deal.caveat":
      "Estimated from asking prices (not closing prices), with 80% confidence.",
    "matches.below_only": "Below expected ({count})",
    "matches.below_only_title":
      "Show only units cheaper than nearly all similar ones",
    "deal.flag_label": "Price vs. similar units",
    "deal.flag_value": "Below expected",
    "deal.flag_short": "below expected",
    "deal.flag_title": "Cheaper than nearly all similar units",
    "deal.flag":
      "Asking {price}: less than nearly all similar units. Check it: a typo or a scam looks like this.",
    "deal.flag_caveat":
      "A signal from the valuation model on asking prices. It is not yet accurate enough to show an estimated price.",
    "matches.relisted_badge": "RELISTED",
    "matches.relisted_title":
      "The agency had listed it before under another listing: their day count was reset, ours wasn't.",
    "matches.on_market": "on the market since {when}",
    "listing.market_since":
      "on the market since {date} (with earlier listings)",
    "matches.converted": "Priced in ARS; USD converted (approx.).",
    "freshness.last": "Last synced from the laptop {when} ({date}).",
    "freshness.never": "Not synced from the laptop yet.",
    "sort.cost_m2": "Cost/m²",
    "sort.price": "Price",
    "sort.newest": "First seen",
    "sort.vs_area": "Cheapest vs area",
    "sort.m2": "m²",
    "sort.rooms": "Rooms",
    "sort.neighborhood": "Neighborhood",
    "sort.address": "Address",
    "sort.site": "Site",
    "all.title": "All listings",
    "all.summary_one":
      "{count} active listing, whether or not it matches a search. A listing with no neighborhood cannot match a neighborhood filter: choose “No neighborhood” to review those.",
    "all.summary_many":
      "{count} active listings, whether or not they match a search. A listing with no neighborhood cannot match a neighborhood filter: choose “No neighborhood” to review those.",
    "all.neighborhood": "Neighborhood",
    "all.site": "Site",
    "all.matches_search": "Matches a search",
    "all.any": "Any",
    "all.no_neighborhood": "No neighborhood · {count}",
    "all.none": "none",
    "all.no_neighborhood_title":
      "There is no neighborhood in this listing data, so it cannot match a neighborhood filter.",
    "all.property": "Property",
    "all.address": "Address",
    "all.price": "Price (USD)",
    "all.cost_m2": "Cost/m²",
    "all.rooms": "Rooms",
    "all.first_seen": "First seen",
    "all.matches": "Matches",
    "all.yes": "Yes",
    "all.no": "No",
    "all.reserved": "RESERVED",
    "all.direction": "Direction",
    "all.per_page": "Per page",
    "all.range": "Showing {first}–{last} of {total}.",
    "all.page": "Page {page} of {pages}",
    "all.pagination": "Pagination",
    "all.previous": "‹ Previous",
    "all.next": "Next ›",
    "all.no_page": "There is nothing on this page.",
    "all.no_filter_results": "No listings with these filters.",
    "all.empty": "No active listings yet.",
    "all.back_first": "Back to page 1",
    "listing.title_fallback": "Listing",
    "listing.not_found": "Listing not found",
    "listing.not_synced": "It may not have been synced yet.",
    "listing.back_matches": "← Matches",
    "listing.view_source": "View on source ↗",
    "listing.current_price": "Current price",
    "listing.cost_m2": "Cost per m²",
    "listing.fact.title": "Listing facts",
    "listing.fact.provenance": "How these facts were obtained",
    "listing.fact.group.costs": "Costs and areas",
    "listing.fact.group.property": "Property details",
    "listing.fact.group.amenities": "Features and amenities",
    "listing.fact.source.structured": "Structured data from the site",
    "listing.fact.source.description": "Listing text",
    "listing.fact.expensas": "Monthly expenses",
    "listing.fact.age": "Age",
    "listing.fact.new": "New build",
    "listing.fact.garage": "Garage",
    "listing.fact.balcony": "Balcony",
    "listing.fact.terrace": "Terrace",
    "listing.fact.floor": "Floor",
    "listing.fact.disposition": "Aspect",
    "listing.fact.orientation": "Orientation",
    "listing.fact.credit": "Mortgage eligible",
    "listing.fact.amenities": "Amenities",
    "listing.fact.bathrooms": "Bathrooms",
    "listing.fact.covered": "Covered area",
    "listing.fact.total": "Total area",
    "listing.fact.age_one": "{count} year",
    "listing.fact.age_many": "{count} years",
    "listing.fact.bathrooms_one": "{count} bathroom",
    "listing.fact.bathrooms_many": "{count} bathrooms",
    "listing.fact.new_yes": "New build",
    "listing.fact.new_no": "Not a new build",
    "listing.fact.garage_yes": "Garage included",
    "listing.fact.garage_no": "No garage",
    "listing.fact.balcony_yes": "Has a balcony",
    "listing.fact.balcony_no": "No balcony",
    "listing.fact.terrace_yes": "Has a terrace",
    "listing.fact.terrace_no": "No terrace",
    "listing.fact.credit_yes": "Mortgage eligible",
    "listing.fact.credit_no": "Not mortgage eligible",
    "listing.fact.no_amenities": "No amenities listed",
    "listing.fact.orientation_value": "{value}",
    "listing.fact.disposition.front": "Front-facing",
    "listing.fact.disposition.rear": "Rear-facing",
    "listing.fact.disposition.interior": "Interior",
    "listing.fact.disposition.side": "Side-facing",
    "listing.fact.amenity.air_conditioning": "Air conditioning",
    "listing.fact.amenity.elevator": "Elevator",
    "listing.fact.amenity.gym": "Gym",
    "listing.fact.amenity.grill": "Grill",
    "listing.fact.amenity.heating": "Heating",
    "listing.fact.amenity.jacuzzi": "Jacuzzi",
    "listing.fact.amenity.laundry": "Laundry",
    "listing.fact.amenity.playroom": "Playroom",
    "listing.fact.amenity.pool": "Pool",
    "listing.fact.amenity.quincho": "Quincho",
    "listing.fact.amenity.sauna": "Sauna",
    "listing.fact.amenity.security_24h": "24-hour security",
    "listing.fact.amenity.solarium": "Solarium",
    "listing.fact.amenity.sports_court": "Sports court",
    "listing.fact.amenity.sum": "Multipurpose room",
    "listing.converted": "≈ USD {price} (converted, approx.)",
    "listing.surface_rooms": "{m2} m² {surface}{rooms}",
    "listing.rooms_suffix": " · {count} rooms",
    "listing.change": "Change since first seen",
    "listing.price_change_one": "{count} price change",
    "listing.price_change_many": "{count} price changes",
    "listing.on_market": "On market",
    "listing.days_one": "{count} day",
    "listing.days_many": "{count} days",
    "listing.first_seen": "first seen {date}",
    "listing.notes": "Your notes",
    "listing.notes_privacy":
      "Only you can read your notes. Please keep personal data (phone numbers, ID numbers) out of them.",
    "listing.note_placeholder":
      "e.g. called the agent; no balcony; visit Saturday 11:00",
    "listing.save_note": "Save note",
    "listing.note_saved": "Note saved.",
    "listing.note_sync": "Synced to your laptop on its next run.",
    "listing.price_history": "Price history",
    "listing.date": "Date",
    "listing.price": "Price",
    "listing.change_short": "Change",
    "listing.first_point": "first seen",
    "listing.no_history": "No price history yet.",
    "cost.title": "Total cost",
    "cost.total": "Price plus buying costs: {range}.",
    "cost.stamp": "Stamp tax (buyer's half): {range}.",
    "cost.commission": "Agency commission incl. VAT (3–4%): {range}.",
    "cost.notary": "Notary, certificates and registration (1.5–3%): {range}.",
    "cost.loan_title": "UVA mortgage",
    "cost.loan":
      "A {loan} loan ({pct}% of the price) over {years} years, {tna}% nominal rate.",
    "cost.payment":
      "First instalment: {usd} (≈ {ars}); in pesos it follows the UVA.",
    "cost.loan_uva":
      "A {loan} loan (≈ {uva} UVA; {pct}% of the price) over {years} years, {tna}% nominal rate.",
    "cost.payment_uva":
      "First instalment: {usd} (≈ {ars}, {uva} UVA); fixed in UVA, in pesos it follows the UVA.",
    "cost.caveat_uva": "UVA at ARS {uva} on {date} (BCRA).",
    "cost.payment_usd": "First instalment: {usd}; in pesos it follows the UVA.",
    "cost.monthly": "Instalment plus expensas: {ars} a month.",
    "cost.cash": "Cash needed (down payment plus costs): {range}.",
    "cost.min_income":
      "Income a bank asks for (instalment up to {ratio}%): {ars}.",
    "cost.income_ok": "With your income, the instalment is {share}%: it fits.",
    "cost.income_over":
      "With your income, the instalment is {share}%: more than a bank usually accepts.",
    "cost.credit_yes": "The listing says it qualifies for a mortgage.",
    "cost.credit_no": "The listing says it does not qualify for a mortgage.",
    "cost.assumptions": "Adjust assumptions",
    "cost.field.loan_pct": "Loan (% of price)",
    "cost.field.years": "Term (years)",
    "cost.field.tna": "Nominal rate (%)",
    "cost.field.income": "Monthly household income (ARS)",
    "cost.field.single_home":
      "It is my only home (stamp tax exempt up to the threshold)",
    "cost.caveat_rate":
      "An estimate, not an offer. Pesos at the MEP dollar of {rate} on {date}. Stamp tax: CABA tax code (2.7% up to ARS 226.1M, 3.5% above); commission: 4% cap for the buyer (Ley 2340).",
    "cost.caveat_no_rate":
      "An estimate, not an offer. No dollar quote yet: the stamp tax spans from exempt to the higher rate. Commission: 4% cap for the buyer (Ley 2340).",
    "places.title": "Nearby",
    "places.subte": "Subte {name}: {dist} away.",
    "places.subte_plain": "Subte: {dist} away.",
    "places.tren": "Train, {name} station: {dist} away.",
    "places.tren_plain": "Train: {dist} away.",
    "places.metrobus": "Metrobús: stop {dist} away.",
    "places.metrobus_plain": "Metrobús: stop {dist} away.",
    "places.park": "Park or square of {ha} ha ({name}): {dist} away.",
    "places.park_plain": "Park or square ({name}): {dist} away.",
    "places.caveat":
      "Straight-line distance from the listing's location, not a walking route. Buenos Aires City open data (CC BY 2.5 AR).",
    "negotiation.title": "Negotiation",
    "negotiation.market_below_q1":
      "Its asking USD/m² is in the cheapest quarter of {barrio} listings this week ({units} units).",
    "negotiation.market_q1_median":
      "Its asking USD/m² is below the {barrio} median this week ({units} units).",
    "negotiation.market_median_q3":
      "Its asking USD/m² is above the {barrio} median this week ({units} units), short of the dearest quarter.",
    "negotiation.market_above_q3":
      "Its asking USD/m² is in the dearest quarter of {barrio} listings this week ({units} units).",
    "negotiation.agency":
      "{agency} cut the price on {share} of its {count} listings.",
    "negotiation.agency_cuts":
      "When it cuts, the first cut usually comes after {days} days and the median total move is {pct}.",
    "negotiation.cuts_none": "No price cut since we first saw it.",
    "negotiation.cuts_one": "Cut once: {pct} since the first price we saw.",
    "negotiation.cuts_many":
      "Cut {count} times: {pct} since the first price we saw.",
    "negotiation.last_cut_today": "The last cut was today.",
    "negotiation.last_cut_one": "The last cut was 1 day ago.",
    "negotiation.last_cut_many": "The last cut was {count} days ago.",
    "negotiation.first_cut":
      "The first cut came {count} days after it was listed.",
    "negotiation.raises_one": "Raised once.",
    "negotiation.raises_many": "Raised {count} times.",
    "negotiation.relisted":
      "It was relisted: days on market count from the first time it appeared.",
    "negotiation.caveat":
      "These are facts from the published history, not a prediction: they don't say what the seller would accept.",
    "chart.aria":
      "Price over time from {from} to {to}. Values are listed in the table below.",
    "chart.caption":
      "Price as published ({currency}). Axis does not start at zero.",
    "sites.title": "Sites & runs",
    "sites.site": "Site",
    "sites.platform": "Platform",
    "sites.status": "Status",
    "sites.last_run": "Last run",
    "sites.last_success": "Last success",
    "sites.paused": "paused",
    "sites.on": "on",
    "sites.off": "off",
    "sites.recent_runs": "Recent runs",
    "sites.started": "Started",
    "sites.trigger": "Trigger",
    "sites.summary": "Summary",
    "sites.no_runs": "No runs synced yet.",
    "sites.open_host": "Open {host} in a new tab",
    "sites.paused_notice": "⚠ {site} is paused (parse anomaly). {note}",
    "sites.replacement_wait":
      "The laptop looks for a replacement scraper config on its next run.",
    "sites.replacement_found_one":
      "A replacement scraper config was generated: it finds {listings} listing ({priced} with a price){known}{incomplete}.",
    "sites.replacement_found_many":
      "A replacement scraper config was generated: it finds {listings} listings ({priced} with a price){known}{incomplete}.",
    "sites.including_known":
      ", including {found} of the {known} already stored",
    "sites.incomplete": "; pagination looked incomplete",
    "sites.decision_done": "{decision}: carried out on the laptop's next run.",
    "sites.apply": "Apply and resume",
    "sites.dismiss": "Dismiss",
    "sites.undo": "Undo",
    "sites.approved": "Approved",
    "sites.rejected": "Rejected",
    "run.title": "Run now",
    "run.explanation":
      "Ask your laptop for a full cycle: apply your filter edits, check requested sites, crawl, and publish the results here. A run refreshes everyone's data, so it is limited to admins and runs cannot follow each other within 5 minutes.",
    "run.never_seen":
      "The laptop has never checked in for run requests. Set up the poller (scheduled_poll.bat, see the manual).",
    "run.last_seen": "Laptop last checked in {when}.",
    "run.asleep": "It may be off or asleep: a request waits until it is back.",
    "run.working": "The laptop is working on it.",
    "run.none": "No run requested yet.",
    "run.requested_by_you": " (asked by you)",
    "run.requested_by_admin": " (asked by another admin)",
    "run.pending": "Requested{asker}. Waiting for the laptop to pick it up…",
    "run.running": "Running on the laptop since {when}{asker}…",
    "run.done": "Last run finished {when}{asker}: {result}",
    "run.failed": "Last run failed {when}{asker}: {result}",
    "run.request": "Run now",
    "run.requested": "Run requested",
    "run.cancel": "Cancel",
    "run.request_success":
      "Requested. Your laptop starts it within a few minutes.",
    "run.already_open": "A run is already waiting or running.",
    "run.too_soon":
      "A run was asked for or finished a moment ago: try again in a few minutes.",
    "run.next_at": "The next run can be asked for at {time}.",
    "run.freshness":
      "The laptop has gone more than {minutes} minutes without checking in.",
    "requests.title": "Add a site",
    "requests.watch_title": "Watch a new agency site",
    "requests.watch_help":
      "On its next run your laptop detects the site's platform (or works out a scraper config for an unknown one), tries a scrape, and enables it if the result passes its quality checks. Anything less certain waits for your review below, together with agencies the laptop's own sweep couldn't decide on.",
    "requests.homepage": "Agency homepage",
    "requests.note": "Note",
    "requests.note_placeholder": "optional, e.g. saw a PH in Coghlan",
    "requests.request": "Request",
    "requests.import_title": "Import public agency list",
    "requests.import_help":
      "Fetches the latest agencies.txt from your public GitHub repo and queues only URLs the viewer does not already know. The laptop checks queued sites on its next run; this page does not crawl them.",
    "requests.import_button": "Import public agency list",
    "requests.list_title": "Requests",
    "requests.site": "Site",
    "requests.added": "Added",
    "requests.status": "Status",
    "requests.result": "Result",
    "requests.empty": "No requests yet.",
    "requests.status.pending": "waiting for the laptop",
    "requests.status.processing": "being checked",
    "requests.status.onboarded": "now watched",
    "requests.status.needs_review": "needs review",
    "requests.status.rejected": "can't be watched",
    "requests.status.error": "error",
    "requests.found_roster": "Found by the laptop's agency sweep",
    "requests.by_you": "Requested by you",
    "requests.withdraw": "Withdraw",
    "requests.waiting_owner": "Waiting for the owner to review it.",
    "requests.approved_next": "Approved: applied on the laptop's next run.",
    "requests.rejected_next": "Rejected: applied on the laptop's next run.",
    "requests.undo": "Undo",
    "requests.approve": "✓ Approve",
    "requests.reject": "✕ Reject",
    "requests.open_host": "Open site",
    "requests.invalid_url":
      "That does not look like a website address (http or https, no login in it).",
    "requests.already_tracked": "Already tracked: {site}.",
    "requests.already_requested":
      "Already requested; it is waiting to be checked.",
    "requests.submitted": "Requested. The laptop checks it on its next run.",
    "requests.duplicate":
      "Someone already requested this site and it is still being checked.",
    "requests.plain_url":
      "Only plain web addresses are accepted: http or https, no login in the address, default port.",
    "requests.importing": "Importing…",
    "requests.fetching": "Fetching the latest public agency list…",
    "requests.http_error": "GitHub returned HTTP {status}.",
    "requests.list_too_large":
      "The public list is larger than the supported 1 MB limit.",
    "requests.no_usable":
      "No usable URLs found. Ignored {count} invalid {line}. Check that agencies.txt contains one HTTP(S) property site per line.",
    "requests.list_empty":
      "The public agency list is empty; there are no URLs to queue yet.",
    "requests.no_new":
      "No new URLs to queue. {skipped} already exist in the site or request records; ignored {duplicates} duplicate {duplicate_line} and {invalid} invalid {invalid_line}.",
    "requests.queueing": "Queueing new URLs: {queued} of {total}…",
    "requests.queued":
      "Queued {queued} URL(s). Skipped {skipped} already known or requested; ignored {duplicates} duplicate {duplicate_line} and {invalid} invalid {invalid_line}. The laptop checks these on its next run.",
    "requests.partial":
      "Queued {queued} of {total} new URL(s) before the import stopped ({message}). Retry is safe; existing sites and requests will be skipped.",
    "requests.import_failed":
      "Import failed ({message}). No new requests were confirmed; you can retry.",
    "requests.retry": "Retry",
    "requests.could_not_save": "Couldn't save: {message}",
    "searches.title": "Searches",
    "searches.description":
      "A listing is a match if it fits any enabled search. Changes are applied by your laptop on its next sync, which also recomputes the matches.",
    "searches.name": "Name",
    "searches.operation": "Operation",
    "searches.currency": "Price currency",
    "searches.sale": "Sale",
    "searches.rent": "Rent",
    "searches.price_min": "Price min",
    "searches.price_max": "Price max",
    "searches.m2_min": "m² min",
    "searches.m2_max": "m² max",
    "searches.rooms_min": "Rooms min",
    "searches.rooms_max": "Rooms max",
    "searches.neighborhoods":
      "Neighborhoods (comma-separated, e.g. Villa Urquiza, Belgrano)",
    "searches.types":
      "Property types (comma-separated; blank for any; a minus excludes, e.g. -Local, -Fondo de comercio)",
    "searches.save": "Save",
    "searches.saved":
      "Saved. Your laptop applies it, and recomputes the matches, on its next sync.",
    "searches.delete": "Delete",
    "searches.delete_confirm": "Delete the search “{name}”?",
    "searches.deleted": "Deleted. The laptop removes it on its next sync.",
    "searches.enabled": "Enabled",
    "searches.default_name": "My search",
    "searches.new_name": "New search",
    "searches.add": "Add a search",
    "searches.added": "Added (off). Set it up and enable it, then save.",
    "searches.maximum":
      "You have the maximum of {count} searches. Delete one to add another.",
    "searches.add_error": "Couldn't add: {message}",
    "searches.save_error": "Couldn't save: {message}",
    "searches.delete_error": "Couldn't delete: {message}",
    "searches.price_error": "The max must be at least the min for {label}.",
    "searches.number_error": "{label} must be a {whole}number, 0 or more.",
    "searches.whole": "whole ",
    "searches.price_group": "price",
    "searches.rooms_group": "rooms",
    "footer.copy":
      "Private viewer · data is synced from the laptop · links open the original listings.",
    "common.no_address": "No address",
    "matches.new_since_visit_one": "{count} new since your last visit",
    "matches.new_since_visit_many": "{count} new since your last visit",
    "matches.reverse_hint": "Change sort direction",
    "matches.listing_one": "listing",
    "matches.listing_many": "listings",
    "matches.rooms": "{count} rooms",
    "all.m2": "m²",
    "all.listing_one": "listing",
    "all.listing_many": "listings",
    "listing.surface.total": "total area",
    "listing.surface.covered": "covered area",
    "listing.surface.land": "land",
    "listing.surface.unknown": "area",
    "sites.trigger.scheduled": "scheduled",
    "sites.trigger.manual": "manual",
    "sites.trigger.cli": "command line",
    "sites.run_status.running": "running",
    "sites.run_status.ok": "successful",
    "sites.run_status.partial": "partial",
    "sites.run_status.failed": "failed",
    "run.done_default": "no details",
    "run.failed_default": "no details",
    "run.could_not_request": "Couldn't request the run: {message}",
    "run.could_not_cancel": "Couldn't cancel: {message}",
    "requests.actions": "Actions",
    "requests.could_not_request": "Couldn't submit the request: {message}",
    "requests.line_one": "line",
    "requests.line_many": "lines",
    "time.never": "never",
    "time.now": "just now",
    "msg.checked":
      "{site}: {seen} {seen_word}, {new} {new_word}, {changes} {changes_word}",
    "msg.checked.seen_one": "listing checked",
    "msg.checked.seen_many": "listings checked",
    "msg.checked.new_one": "new",
    "msg.checked.new_many": "new",
    "msg.checked.changes_one": "price change",
    "msg.checked.changes_many": "price changes",
    "msg.skipped": "{site}: skipped (already paused)",
    "msg.anomaly": "{site}: parse anomaly, paused",
    "msg.failed": "{site}: failed ({error})",
    "msg.timed_out": "{site}: timed out after {secs}s (delisting skipped)",
    "msg.incomplete": " (incomplete)",
    "msg.run_failed": "Run failed: {error}",
    "msg.no_sites": "Run completed (no enabled sites).",
    "msg.no_price":
      "{without} of {total} cards had no price: did the site change?",
    "msg.paused_review": " Paused until reviewed.",
    "time.minutes": "{count} min ago",
    "time.hours": "{count} h ago",
    "time.days_one": "{count} day ago",
    "time.days_many": "{count} days ago",
  },
};
for (const lang of LANGS) Object.assign(DICT[lang], VIEWER_DICT[lang]);

export const LOCALES = { es: "es-AR", en: "en-US" };
export function getLocale(lang = getLang()) {
  return LOCALES[lang] || LOCALES[DEFAULT_LANG];
}

export function getLang() {
  try {
    const saved = localStorage.getItem(KEY);
    if (LANGS.includes(saved)) return saved;
  } catch {
    /* storage blocked: the default */
  }
  return DEFAULT_LANG;
}

export function hasChosenLang() {
  try {
    return LANGS.includes(localStorage.getItem(KEY));
  } catch {
    return false;
  }
}

export function setLang(lang) {
  if (!LANGS.includes(lang)) return;
  try {
    localStorage.setItem(KEY, lang);
  } catch {
    /* storage blocked: per page load */
  }
}

// t("start.err.number", { label: "Price" }) -> the text in the current language, with {placeholders} filled.
export function t(key, vars = {}, lang = getLang()) {
  const text = (DICT[lang] && DICT[lang][key]) ?? DICT.en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) =>
    vars[name] === undefined ? `{${name}}` : String(vars[name]),
  );
}

// Run summaries and parser notes are stored in English by the laptop (data contract unchanged);
// the viewer rewrites the known shapes into the user's language and leaves anything else as is.
/** @type {[RegExp, string, string[]][]} */
const STORED_MESSAGES = [
  [/^Run failed: (.*)$/s, "msg.run_failed", ["error"]],
  [/^Run completed \(no enabled sites\)\.$/, "msg.no_sites", []],
  [/^(.+?): skipped \(already paused\)$/, "msg.skipped", ["site"]],
  [/^(.+?): parse anomaly, paused$/, "msg.anomaly", ["site"]],
  [/^(.+?): failed \((.*)\)$/s, "msg.failed", ["site", "error"]],
  [
    /^(.+?): timed out after (\d+)s \(delisting skipped\)$/,
    "msg.timed_out",
    ["site", "secs"],
  ],
  [
    /^(.+?): (\d+) listings checked, (\d+) new, (\d+) price changes$/,
    "msg.checked",
    ["site", "seen", "new", "changes"],
  ],
];

/**
 * Pick the singular (`<key>_one`, count 1) or plural (`<key>_many`, any other count, 0 included) form.
 * Spanish and English share this rule; extra `vars` fill the placeholders and `{count}` is always set.
 * @param {string} key
 * @param {number} count
 * @param {Record<string, string | number>} [vars]
 * @param {string} [lang]
 */
export function tn(key, count, vars = {}, lang = getLang()) {
  return t(
    count === 1 ? `${key}_one` : `${key}_many`,
    { count, ...vars },
    lang,
  );
}

export function localizeStored(text, lang = getLang()) {
  if (!text) return "";
  return text
    .split(" | ")
    .map((part) => {
      let incomplete = false;
      let body = part;
      if (body.endsWith(" (incomplete)")) {
        incomplete = true;
        body = body.slice(0, -" (incomplete)".length);
      }
      for (const [re, key, names] of STORED_MESSAGES) {
        // English is stored as is, except the counts line, which gets its singular forms.
        if (lang === "en" && key !== "msg.checked") continue;
        const m = body.match(re);
        if (!m) continue;
        const vars = {};
        names.forEach((n, i) => (vars[n] = m[i + 1]));
        if (key === "msg.checked") {
          for (const n of ["seen", "new", "changes"])
            vars[`${n}_word`] = tn(
              `msg.checked.${n}`,
              Number(vars[n]),
              {},
              lang,
            );
        }
        return (
          t(key, vars, lang) + (incomplete ? t("msg.incomplete", {}, lang) : "")
        );
      }
      if (lang === "en") return part;
      const np = part.match(
        /^(\d+) of (\d+) cards had a price\W+selector drift\?( Paused until reviewed\.)?$/,
      );
      if (np) {
        return (
          t("msg.no_price", { without: np[1], total: np[2] }, lang) +
          (np[3] ? t("msg.paused_review", {}, lang) : "")
        );
      }
      return part;
    })
    .join(" | ");
}
