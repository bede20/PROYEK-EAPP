/* Helper umum: CSRF, konfirmasi, menu mobile, geolokasi */
const csrfToken = () => document.querySelector('meta[name="csrf-token"]').content;

async function postJSON(url, data) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
    body: JSON.stringify(data),
  });
  let body = {};
  try { body = await r.json(); } catch (_) {}
  return { status: r.status, ok: r.ok, body };
}

function getPosition(timeoutMs = 6000) {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve(null);
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude }),
      () => resolve(null),
      { enableHighAccuracy: true, timeout: timeoutMs, maximumAge: 15000 }
    );
  });
}

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-confirm]");
  if (el && !confirm(el.dataset.confirm)) { e.preventDefault(); e.stopPropagation(); }
  if (e.target.closest("#menu-toggle")) document.querySelector(".side").classList.toggle("open");
});

/* isi lokasi otomatis pada form yang punya input lat/lng */
document.addEventListener("DOMContentLoaded", async () => {
  const forms = document.querySelectorAll("form[data-geo]");
  if (!forms.length) return;
  const pos = await getPosition();
  forms.forEach((f) => {
    if (pos) {
      f.querySelector('[name="lat"]').value = pos.lat;
      f.querySelector('[name="lng"]').value = pos.lng;
    }
    const s = f.querySelector(".geo-status");
    if (s) s.textContent = pos ? "Lokasi terdeteksi." : "Lokasi tidak tersedia (hanya masalah jika sesi memakai batas area).";
  });
});
