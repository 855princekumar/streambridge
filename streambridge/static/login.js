/* StreamBridge standalone sign-in. The password goes only in the body of one same-origin request. */
(function () {
  'use strict';
  document.getElementById('signin').addEventListener('submit', async (e) => {
    e.preventDefault();
    const msg = document.getElementById('msg');
    msg.textContent = '';
    try {
      const r = await fetch('api/login', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'streambridge' },
        body: JSON.stringify({ user: document.getElementById('user').value.trim(),
                               password: document.getElementById('password').value,
                               csrf_token: document.getElementById('csrf_token').value })
      });
      const d = await r.json();
      if (r.ok && d.success) { location.href = './'; return; }
      msg.textContent = d.message || 'Not signed in.';
    } catch (err) { msg.textContent = 'StreamBridge did not answer.'; }
    document.getElementById('password').value = '';
  });
})();
