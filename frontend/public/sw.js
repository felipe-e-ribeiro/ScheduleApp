// Service worker do Pulso: só notificações (sem cache offline).
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

// Toda mensagem vira notificação visível (o iOS exige isso). Lembrete de
// hábito traz o token de confirmação: aparece o botão "Confirmar".
self.addEventListener('push', (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data ? e.data.text() : '' }; }
  const options = {
    body: d.body || '',
    tag: d.tag || undefined,
    renotify: !!d.tag,
    requireInteraction: !!d.confirm,
    icon: '/icons/icon-192.png',
    badge: '/icons/badge-96.png',
    lang: 'pt-BR',
    vibrate: [200, 100, 200],
    data: { url: d.url || '/', confirm: d.confirm || null },
  };
  if (d.confirm) options.actions = [{ action: 'confirm', title: '✓ Confirmar' }];
  e.waitUntil(self.registration.showNotification(d.title || 'Pulso', options));
});

async function openUrl(path) {
  const url = new URL(path || '/', self.location.origin).href;
  const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  const win = wins.find((c) => new URL(c.url).origin === self.location.origin);
  if (win) {
    try { await win.navigate(url); } catch { /* janela não controlada */ }
    return win.focus();
  }
  return self.clients.openWindow(url);
}

// "Confirmar": usa o mesmo link assinado do Telegram, sem abrir o app. Se
// não der (cedo demais, sem rede), abre a tela de confirmação.
async function confirmFromNotification(n) {
  const c = n.data && n.data.confirm;
  const qs = new URLSearchParams({ occurrence: String(c.occurrence), token: c.token });
  try {
    const r = await fetch(`/api/occurrences/confirm?${qs}`, { method: 'POST' });
    if (!r.ok) throw new Error(String(r.status));
    await self.registration.showNotification('Confirmado ✓', {
      body: n.title.replace(/^(Hora de|Ainda pendente:)\s*/, ''),
      tag: n.tag || undefined,
      icon: '/icons/icon-192.png',
      badge: '/icons/badge-96.png',
      silent: true,
      data: { url: '/' },
    });
  } catch {
    await openUrl(n.data.url);
  }
}

self.addEventListener('notificationclick', (e) => {
  const n = e.notification;
  n.close();
  if (e.action === 'confirm' && n.data && n.data.confirm) e.waitUntil(confirmFromNotification(n));
  else e.waitUntil(openUrl(n.data && n.data.url));
});
