// Spanish / English texts for the pages written for new people (the welcome, the first search, the Account page;
// Issue #163). The rest of the viewer is still English: translating it all is a separate piece of work.
// Spanish is the default; the choice is kept in this browser (and mirrored in the person's preferences).
export const LANGS = ["es", "en"];
export const DEFAULT_LANG = "es";
const KEY = "pw.lang";

export const DICT = {
  es: {
    "welcome.title": "Bienvenido a Property Watcher",
    "welcome.what": "Property Watcher revisa los sitios de las inmobiliarias de la lista compartida y te muestra solo las publicaciones que cumplen tus búsquedas: barrio, precio, superficie, ambientes y tipo de propiedad.",
    "welcome.shared": "La lista de sitios es de todos: cualquiera puede proponer una inmobiliaria nueva en «Add a site». Tus búsquedas, tus coincidencias, lo que marcás como visto o descartado y tus notas son solo tuyos.",
    "welcome.steps": "Cómo empezar",
    "welcome.step1": "Creá tu primera búsqueda (te lleva un minuto).",
    "welcome.step2": "Las coincidencias aparecen después de la próxima sincronización de la computadora que hace el rastreo.",
    "welcome.step3": "Si querés, activá el resumen por e-mail en Account.",
    "welcome.cta": "Crear mi primera búsqueda",
    "welcome.help": "Cómo funciona",
    "start.title": "Tu primera búsqueda",
    "start.intro": "Contanos qué buscás. Todo es opcional salvo la operación: podés cambiarlo después en Searches.",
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
    "start.hoods.none": "Todavía no hay barrios para elegir: el rastreo aún no cargó publicaciones.",
    "start.types": "Tipos de propiedad",
    "start.types.help": "Separados por coma; vacío = cualquiera. Un guion adelante excluye: «-Local, -Fondo de comercio».",
    "start.save": "Crear búsqueda",
    "start.err.number": "{label} tiene que ser un número.",
    "start.err.range": "El precio máximo no puede ser menor que el mínimo.",
    "start.err.save": "No se pudo guardar: {message}",
    "start.done.title": "Listo, tu búsqueda está creada",
    "start.done.body": "Las coincidencias aparecen después de la próxima sincronización. {synced}",
    "start.done.synced": "Última sincronización: {when}.",
    "start.done.never": "Todavía no hubo una sincronización.",
    "start.done.matches": "Ver mis coincidencias",
    "start.done.alerts": "Elegí cómo querés enterarte de las novedades en Account.",
    "account.title": "Cuenta",
    "account.signed": "Sesión iniciada como {email}. Tu cuenta se administra en Zalonline.",
    "account.digest.title": "Resumen por e-mail",
    "account.digest.body": "Un e-mail por corrida a {email}, solo cuando hay algo nuevo que cumple tus búsquedas. Dice cuántas, nunca cuáles ni a qué precio. Desactivado por defecto.",
    "account.digest.on": "Quiero recibir el resumen",
    "account.digest.drops": "Incluir bajas de precio",
    "account.lang": "Idioma",
    "account.save": "Guardar",
    "account.saved.on": "Guardado. Recibirás un e-mail por corrida cuando haya novedades en tus búsquedas.",
    "account.saved.off": "Guardado. Sin e-mails.",
    "account.err": "No se pudo guardar: {message}",
    "account.howto": "Cómo funciona Property Watcher",
    "account.delete.title": "Borrar mis datos",
    "account.delete.body": "Borra todo lo que Property Watcher guarda sobre vos: tus búsquedas, tus coincidencias, lo que marcaste como visto o descartado, tus notas y tus preferencias. Los sitios que propusiste quedan para todos, pero sin tu nombre. No se puede deshacer. Tu cuenta sigue existiendo: se borra en Zalonline.",
    "account.delete.confirm": "Escribí {word} para confirmar",
    "account.delete.word": "BORRAR",
    "account.delete.button": "Borrar mis datos",
    "account.delete.done": "Listo: se borraron {searches} búsqueda(s), {triage} marca(s) o nota(s) y {matches} coincidencia(s).",
    "account.delete.owner": "Tus búsquedas y notas son una copia de las de la laptop: se borran allá, en la app local.",
    "banner.nosearch": "Todavía no tenés búsquedas, por eso nada coincide.",
    "banner.nosearch.cta": "Crear la primera",
  },
  en: {
    "welcome.title": "Welcome to Property Watcher",
    "welcome.what": "Property Watcher checks the agency sites on the shared list and shows you only the listings that fit your searches: neighborhood, price, size, rooms and type.",
    "welcome.shared": "The list of sites is everyone's: anyone can propose a new agency in \"Add a site\". Your searches, your matches, what you mark as seen or dismissed and your notes are yours alone.",
    "welcome.steps": "How to start",
    "welcome.step1": "Create your first search (it takes a minute).",
    "welcome.step2": "Matches appear after the next sync of the computer that does the crawling.",
    "welcome.step3": "If you like, turn on the e-mail digest in Account.",
    "welcome.cta": "Create my first search",
    "welcome.help": "How it works",
    "start.title": "Your first search",
    "start.intro": "Tell us what you are looking for. Everything is optional except the operation: you can change it later in Searches.",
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
    "start.hoods.none": "There are no neighborhoods to pick yet: the crawler has not loaded listings.",
    "start.types": "Property types",
    "start.types.help": "Comma-separated; blank = any. A minus in front excludes: \"-Local, -Fondo de comercio\".",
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
    "account.signed": "Signed in as {email}. Your account itself is managed in Zalonline.",
    "account.digest.title": "E-mail digest",
    "account.digest.body": "One e-mail per run to {email}, only when something new matches your searches. It says how many, never which listings or prices. Off by default.",
    "account.digest.on": "Send me the digest",
    "account.digest.drops": "Include price drops",
    "account.lang": "Language",
    "account.save": "Save",
    "account.saved.on": "Saved. You will get one e-mail per run when something new matches your searches.",
    "account.saved.off": "Saved. No e-mails.",
    "account.err": "Couldn't save: {message}",
    "account.howto": "How Property Watcher works",
    "account.delete.title": "Delete my data",
    "account.delete.body": "Removes everything Property Watcher keeps about you: your searches, your matches, what you marked seen or dismissed, your notes and your preferences. Sites you suggested stay for everyone, without your name. This can't be undone. Your account itself stays: it is removed in Zalonline.",
    "account.delete.confirm": "Type {word} to confirm",
    "account.delete.word": "DELETE",
    "account.delete.button": "Delete my data",
    "account.delete.done": "Done: deleted {searches} search(es), {triage} seen/dismissed mark(s) or note(s) and {matches} match(es).",
    "account.delete.owner": "Your searches and notes are a copy of the laptop's: delete them there, in the local app.",
    "banner.nosearch": "You have no searches yet, so nothing matches.",
    "banner.nosearch.cta": "Create the first one",
  },
};

export function getLang() {
  try {
    const saved = localStorage.getItem(KEY);
    if (LANGS.includes(saved)) return saved;
  } catch { /* storage blocked: the default */ }
  return DEFAULT_LANG;
}

export function hasChosenLang() {
  try { return LANGS.includes(localStorage.getItem(KEY)); } catch { return false; }
}

export function setLang(lang) {
  if (!LANGS.includes(lang)) return;
  try { localStorage.setItem(KEY, lang); } catch { /* storage blocked: per page load */ }
}

// t("start.err.number", { label: "Price" }) -> the text in the current language, with {placeholders} filled.
export function t(key, vars = {}, lang = getLang()) {
  const text = (DICT[lang] && DICT[lang][key]) ?? DICT.en[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (_, name) => (vars[name] === undefined ? `{${name}}` : String(vars[name])));
}
