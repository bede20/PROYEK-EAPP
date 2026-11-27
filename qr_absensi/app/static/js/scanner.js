/* Pembungkus html5-qrcode. Kamera hanya berfungsi di localhost atau HTTPS. */
function startScanner(elementId, onDecode, statusEl) {
  const setStatus = (t) => { if (statusEl) statusEl.textContent = t; };
  if (typeof Html5Qrcode === "undefined") { setStatus("Library scanner gagal dimuat."); return null; }
  if (!window.isSecureContext) {
    setStatus("Kamera diblokir browser karena halaman tidak aman (bukan HTTPS/localhost). " +
              "Jalankan server dengan --https, atau gunakan kamera bawaan HP / input manual.");
    return null;
  }
  const scanner = new Html5Qrcode(elementId);
  scanner.start(
    { facingMode: "environment" },
    { fps: 10, qrbox: (w, h) => { const s = Math.floor(Math.min(w, h) * 0.75); return { width: s, height: s }; } },
    (text) => onDecode(text),
    () => {}
  ).then(() => setStatus("Arahkan kamera ke QR."))
   .catch((err) => setStatus("Tidak bisa membuka kamera: " + err));
  return scanner;
}
function stopScanner(scanner) { if (scanner) scanner.stop().catch(() => {}); }
