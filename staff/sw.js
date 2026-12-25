// RUFFHOUSE staff portal service worker
// Push notifications + app icon badge count (Badging API).
// Badge counts unread 日報/コメント notifications on this device only.
// It clears when the notification is tapped or nippo.html is opened.
// Android does not support setAppBadge; the OS shows its own dot instead.

const BADGE_CACHE = 'ruffhouse-badge-v1';

function badgeKey() {
  return new URL('__badge_count__', self.registration.scope).href;
}

async function getBadgeCount() {
  try {
    const cache = await caches.open(BADGE_CACHE);
    const res = await cache.match(badgeKey());
    if (!res) return 0;
    const n = parseInt(await res.text(), 10);
    return Number.isFinite(n) && n > 0 ? n : 0;
  } catch (e) {
    return 0;
  }
}

async function setBadgeCount(count) {
  try {
    const cache = await caches.open(BADGE_CACHE);
    await cache.put(badgeKey(), new Response(String(count)));
  } catch (e) { /* ignore */ }
  try {
    if (count > 0 && navigator.setAppBadge) {
      await navigator.setAppBadge(count);
    } else if (count === 0 && navigator.clearAppBadge) {
      await navigator.clearAppBadge();
    }
  } catch (e) { /* unsupported platform: notification itself still shows */ }
}

async function incrementBadge() {
  const count = (await getBadgeCount()) + 1;
  await setBadgeCount(count);
}

async function clearBadge() {
  await setBadgeCount(0);
}

function isNippoUrl(url) {
  return typeof url === 'string' && url.indexOf('/staff/nippo.html') !== -1;
}

self.addEventListener('install', event => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener('activate', event => {
  event.waitUntil(clients.claim());
});

self.addEventListener('push', event => {
  let data = {};
  try { data = event.data.json(); } catch (e) { /* ignore */ }
  const title = data.title || 'RUFFHOUSE スタッフ';
  const url = data.url || 'https://takamatsu-live.github.io/staff/nippo.html';
  const tasks = [self.registration.showNotification(title, {
    body: data.body || '',
    icon: 'icon-192.png',
    badge: 'icon-192.png',
    data: { url },
  })];
  if (isNippoUrl(url)) tasks.push(incrementBadge());
  event.waitUntil(Promise.all(tasks));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) ||
    'https://takamatsu-live.github.io/staff/nippo.html';
  const tasks = [clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    for (const client of list) {
      if ('focus' in client) { client.navigate(url); return client.focus(); }
    }
    return clients.openWindow(url);
  })];
  if (isNippoUrl(url)) tasks.push(clearBadge());
  event.waitUntil(Promise.all(tasks));
});

self.addEventListener('message', event => {
  if (event.data && event.data.type === 'clear-badge') {
    event.waitUntil(clearBadge());
  }
});
