(() => {
  'use strict';
  const status = document.getElementById('status');
  const button = document.getElementById('confirm');
  const fragment = location.hash;
  history.replaceState(null, '', location.pathname);
  const params = new URLSearchParams(fragment.startsWith('#claim=') ? fragment.slice(7) : '');
  const id = params.get('id');
  let token = params.get('token');
  const keys = [...params.keys()];
  const valid = keys.length === 2 && new Set(keys).size === 2 && keys.includes('id') && keys.includes('token') && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id || '') && /^[A-Za-z0-9_-]{43}$/.test(token || '');
  params.delete('token');
  if (!valid) { status.textContent = "M\u1edf trang b\u1eb1ng m\u00e3 QR m\u1edbi do nh\u00e2n vi\u00ean cung c\u1ea5p."; token = null; return; }
  status.textContent = "M\u00e3 \u0111\u00e3 s\u1eb5n s\u00e0ng. Nh\u1ea5n x\u00e1c nh\u1eadn trong th\u1eddi h\u1ea1n nh\u1eadn th\u1ebb.";
  button.disabled = false;
  button.addEventListener('click', async () => {
    if (button.disabled || !token) return;
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    status.textContent = "\u0110ang g\u1eedi x\u00e1c nh\u1eadn...";
    try {
      const response = await fetch('/api/v3-ext/qr-rfid/v1/claim', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({enrollment_id: id, token}), credentials: 'omit', cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(15000)});
      if (response.ok) {
        const value = await response.json();
        if (value.state !== 'CLAIMED') throw new Error('Invalid result');
        token = null;
        status.textContent = "\u0110\u00e3 nh\u1eadn th\u1ebb. B\u00e1o nh\u00e2n vi\u00ean \u0111\u1ec3 qu\u1eb9t v\u00e0 li\u00ean k\u1ebft RFID.";
        button.textContent = "\u0110\u00e3 x\u00e1c nh\u1eadn";
      } else if (response.status === 409 || response.status === 422) {
        token = null;
        status.textContent = "M\u00e3 \u0111\u00e3 d\u00f9ng, h\u1ebft h\u1ea1n ho\u1eb7c kh\u00f4ng h\u1ee3p l\u1ec7. Nh\u1edd nh\u00e2n vi\u00ean ki\u1ec3m tra.";
      } else {
        status.textContent = response.status === 429 ? "Qu\u00e1 nhi\u1ec1u y\u00eau c\u1ea7u. Nh\u1edd nh\u00e2n vi\u00ean ki\u1ec3m tra." : "D\u1ecbch v\u1ee5 ch\u01b0a s\u1eb5n s\u00e0ng. Nh\u1edd nh\u00e2n vi\u00ean ki\u1ec3m tra.";
      }
    } catch {
      status.textContent = "Ch\u01b0a x\u00e1c minh \u0111\u01b0\u1ee3c k\u1ebft qu\u1ea3 do k\u1ebft n\u1ed1i. Nh\u1edd nh\u00e2n vi\u00ean ki\u1ec3m tra; kh\u00f4ng t\u1ef1 qu\u00e9t l\u1ea1i.";
    } finally { button.removeAttribute('aria-busy'); }
  });
})();
