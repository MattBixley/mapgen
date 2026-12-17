// Shared by both tabs: the page helpers and the map with its background layers.
const $ = (id) => document.getElementById(id);

function msg(text, kind = "") { $("msg").textContent = text; $("msg").className = kind; }

// Text for innerHTML: server and remote values are escaped.
function esc(value) {
  return String(value).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function makeMap() {
  const map = L.map("map").setView([-41.3, 173.5], 6);
  const osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    { maxZoom: 19, attribution: "© OpenStreetMap contributors" });
  const aerial = L.tileLayer("/tiles/aerial/{z}/{x}/{y}",
    { maxZoom: 21, maxNativeZoom: 20, attribution: "LINZ Basemaps (CC BY 4.0)" });
  aerial.addTo(map);
  L.control.layers({ "LINZ aerial": aerial, "OpenStreetMap": osm }, null, { collapsed: false }).addTo(map);
  // Without aerial tiles (no key, key refused, LINZ unreachable): say why and show OSM.
  aerial.on("tileerror", async (e) => {
    if (!map.hasLayer(aerial)) return;
    const res = await fetch(e.tile.src).catch(() => null);
    if (res && (res.ok || res.status === 404 && !res.headers.get("X-Mapgen-No-Key"))) return;  // one lost or missing tile
    if (!map.hasLayer(aerial)) return;
    const why = res ? (await res.json().catch(() => ({}))).error || res.statusText : "the picker is not running";
    aerial.remove(); osm.addTo(map);
    msg(`No LINZ aerial photos (${why}): showing OpenStreetMap.`, "err");
  });
  L.control.scale({ imperial: false }).addTo(map);
  return map;
}
