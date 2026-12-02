const API_BASE = window.location.origin;
const SESSION_KEY = "hydropulse.mobile.session";
const loginPanel = document.querySelector("#login-panel");
const loggerPanel = document.querySelector("#logger-panel");
const message = document.querySelector("#message");
const notificationStatus = document.querySelector("#notification-status");
let session = readSession();
let reminderSettings = {
  enabled: true,
  inactivity_hours: 2,
  wake_hour: 7,
  sleep_hour: 22,
  snooze_until: null,
};
let lastLoggedAt = null;
let reminderTimer = null;
let reconnectTimer = null;
let todayTotalMl = 0;
let dailyGoalMl = 0;
let apiAvailable = navigator.onLine;
let pushConfigured = false;
let backgroundPushEnabled = false;

function readSession() {
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
  } catch {
    return null;
  }
}

function queueKey() {
  return `hydropulse.mobile.queue.${session.username}`;
}

function summaryKey() {
  return `hydropulse.mobile.summary.${session.username}`;
}

function notifiedKey() {
  return `hydropulse.mobile.last-reminder.${session.username}`;
}

function readQueue() {
  try {
    return JSON.parse(localStorage.getItem(queueKey()) || "[]");
  } catch {
    return [];
  }
}

function saveQueue(queue) {
  localStorage.setItem(queueKey(), JSON.stringify(queue));
  renderQueue();
}

function setMessage(text, isError = false) {
  message.textContent = text;
  message.dataset.state = isError ? "error" : "success";
}

function setSession(nextSession) {
  session = nextSession;
  if (session) {
    localStorage.setItem(SESSION_KEY, JSON.stringify(session));
    loginPanel.hidden = true;
    loggerPanel.hidden = false;
    document.querySelector("#account-name").textContent = session.username;
    restoreCachedSummary();
    updateNotificationStatus();
    refreshPushSubscriptionStatus().catch((error) => {
      setMessage(`Could not check push subscription status: ${error.message}`, true);
    });
    refresh();
    window.clearInterval(reminderTimer);
    window.clearInterval(reconnectTimer);
    reminderTimer = window.setInterval(checkBrowserReminder, 30000);
    reconnectTimer = window.setInterval(() => {
      if (navigator.onLine && (!apiAvailable || readQueue().length)) {
        apiAvailable = true;
        refresh();
      }
    }, 15000);
  } else {
    localStorage.removeItem(SESSION_KEY);
    loginPanel.hidden = false;
    loggerPanel.hidden = true;
    window.clearInterval(reminderTimer);
    window.clearInterval(reconnectTimer);
  }
}

async function refreshPushSubscriptionStatus() {
  if (!session || !("serviceWorker" in navigator) || !("PushManager" in window)) return;
  const registration = await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.getSubscription();
  backgroundPushEnabled = Boolean(subscription);
  updateNotificationStatus();
}

function authHeaders() {
  return {
    "Content-Type": "application/json",
    Authorization: `Bearer ${session.access_token}`,
  };
}

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: { ...authHeaders(), ...(options.headers || {}) },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.detail || `Request failed (${response.status}).`);
  }
  return payload;
}

function renderQueue() {
  if (!session) return;
  const queue = readQueue();
  const pending = queue.length;
  const pendingMl = queue.reduce((total, entry) => total + Number(entry.intake_ml || 0), 0);
  const status = document.querySelector("#queue-status");
  status.textContent = pending
    ? `${pending} drink ${pending === 1 ? "entry is" : "entries are"} waiting to sync.`
    : "No pending entries.";
  if (dailyGoalMl) {
    const visibleTotal = todayTotalMl + pendingMl;
    document.querySelector("#progress-value").textContent =
      `${visibleTotal.toLocaleString()} ml of ${dailyGoalMl.toLocaleString()} ml` +
      (pending ? " including pending entries" : "");
    document.querySelector("#progress-bar").value =
      Math.min(100, Math.round((visibleTotal / dailyGoalMl) * 100));
  }
}

function restoreCachedSummary() {
  try {
    const cached = JSON.parse(localStorage.getItem(summaryKey()) || "null");
    if (cached) {
      todayTotalMl = Number(cached.today_total_ml) || 0;
      dailyGoalMl = Number(cached.daily_goal_ml) || 0;
      lastLoggedAt = cached.last_logged_at || null;
      if (cached.reminder_settings) reminderSettings = cached.reminder_settings;
    }
  } catch {
    todayTotalMl = 0;
    dailyGoalMl = 0;
    lastLoggedAt = null;
  }
  const queuedEntries = readQueue();
  if (queuedEntries.length) {
    lastLoggedAt = queuedEntries[queuedEntries.length - 1].timestamp || lastLoggedAt;
  }
  renderQueue();
}

function saveCachedSummary() {
  localStorage.setItem(
    summaryKey(),
    JSON.stringify({
      today_total_ml: todayTotalMl,
      daily_goal_ml: dailyGoalMl,
      last_logged_at: lastLoggedAt,
      reminder_settings: reminderSettings,
    }),
  );
}

async function refresh() {
  if (!session) return;
  if (!navigator.onLine || !apiAvailable) {
    document.querySelector("#connection-status").textContent =
      navigator.onLine
        ? "Server unavailable; drinks will stay saved on this device until it reconnects."
        : "Offline; new drinks will be saved on this device.";
    restoreCachedSummary();
    return;
  }
  document.querySelector("#connection-status").textContent = "Online";
  renderQueue();
  try {
    const [summary, history, settings, pushStatus] = await Promise.all([
      request(`/today/${encodeURIComponent(session.username)}`),
      request(`/history/${encodeURIComponent(session.username)}?limit=1`),
      request(`/reminders/settings/${encodeURIComponent(session.username)}`),
      request("/push/vapid-public-key"),
    ]);
    pushConfigured = pushStatus.configured;
    const registration = await navigator.serviceWorker?.ready;
    backgroundPushEnabled = Boolean(await registration?.pushManager?.getSubscription());
    todayTotalMl = summary.today_total_ml;
    dailyGoalMl = summary.daily_goal_ml;
    reminderSettings = settings;
    const queuedEntries = readQueue();
    lastLoggedAt = queuedEntries.length
      ? queuedEntries[queuedEntries.length - 1].timestamp
      : history.history[0]?.timestamp || null;
    apiAvailable = true;
    saveCachedSummary();
    updateNotificationStatus();
    renderQueue();
    await syncQueue();
    checkBrowserReminder();
  } catch (error) {
    if (error instanceof TypeError) {
      apiAvailable = false;
      document.querySelector("#connection-status").textContent =
        navigator.onLine
          ? "Server unavailable; drinks will stay saved on this device until it reconnects."
          : "Offline; new drinks will be saved on this device.";
      restoreCachedSummary();
    }
    setMessage(error.message, true);
  }
}

function localTimestamp() {
  const now = new Date();
  const pad = (value) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ` +
    `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
}

function newEntryId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function addToQueue(intakeMl) {
  const queue = readQueue();
  const entry = {
    client_entry_id: newEntryId(),
    intake_ml: intakeMl,
    beverage_type: "Water",
    timestamp: localTimestamp(),
    notes: document.querySelector("#entry-notes").value.trim(),
  };
  queue.push(entry);
  try {
    saveQueue(queue);
    lastLoggedAt = entry.timestamp;
    localStorage.removeItem(notifiedKey());
    saveCachedSummary();
  } catch (error) {
    setMessage(`Could not save this drink on the device: ${error.message}`, true);
    return;
  }
  document.querySelector("#entry-notes").value = "";
  setMessage(navigator.onLine && apiAvailable ? "Drink saved. Syncing now." : "Drink saved on this device.");
  if (navigator.onLine && apiAvailable) syncQueue();
}

async function syncQueue() {
  if (!session || !navigator.onLine || !apiAvailable) return;
  const queue = readQueue();
  while (queue.length) {
    try {
      const result = await request("/log-intake/", {
        method: "POST",
        body: JSON.stringify({ user_id: session.username, ...queue[0] }),
      });
      todayTotalMl = result.today_total_ml;
      dailyGoalMl = result.daily_goal_ml;
      lastLoggedAt = queue[0].timestamp;
      saveCachedSummary();
      queue.shift();
      saveQueue(queue);
    } catch (error) {
      if (error instanceof TypeError) {
        apiAvailable = false;
        document.querySelector("#connection-status").textContent =
          navigator.onLine
            ? "Server unavailable; pending entries remain saved on this device."
            : "Offline; pending entries remain saved on this device.";
        return;
      }
      if (error.message.includes("Invalid or expired session")) {
        setMessage("Sign in again when online to sync pending drinks.", true);
      } else {
        document.querySelector("#connection-status").textContent =
          "Could not sync yet. Pending entries remain saved on this device.";
      }
      return;
    }
  }
  setMessage("All pending drinks are synced.");
}

async function checkBrowserReminder() {
  if (
    !session ||
    backgroundPushEnabled ||
    document.visibilityState !== "visible" ||
    !("Notification" in window) ||
    Notification.permission !== "granted" ||
    !reminderSettings.enabled
  ) {
    return;
  }
  const now = new Date();
  const wakeHour = Number(reminderSettings.wake_hour ?? 7);
  const sleepHour = Number(reminderSettings.sleep_hour ?? 22);
  if (now.getHours() < wakeHour || now.getHours() >= sleepHour) return;
  const snoozeUntil = reminderSettings.snooze_until
    ? new Date(reminderSettings.snooze_until.replace(" ", "T"))
    : null;
  if (snoozeUntil && !Number.isNaN(snoozeUntil.getTime()) && now < snoozeUntil) return;
  const lastEntry = lastLoggedAt ? new Date(lastLoggedAt.replace(" ", "T")) : null;
  const reference = lastEntry && !Number.isNaN(lastEntry.getTime())
    ? lastEntry
    : new Date(now.getFullYear(), now.getMonth(), now.getDate(), wakeHour);
  const thresholdMs = Number(reminderSettings.inactivity_hours || 2) * 3600000;
  if (now.getTime() - reference.getTime() < thresholdMs) return;
  const lastNotified = Number(localStorage.getItem(notifiedKey()) || 0);
  if (now.getTime() - lastNotified < thresholdMs) return;
  try {
    const registration = await navigator.serviceWorker?.ready;
    if (registration?.showNotification) {
      await registration.showNotification("HydroPulse hydration reminder", {
        body: "It has been a while since your last logged drink.",
        icon: "./icon.svg",
      });
    } else {
      new Notification("HydroPulse hydration reminder", {
        body: "It has been a while since your last logged drink.",
        icon: "./icon.svg",
      });
    }
    localStorage.setItem(notifiedKey(), String(now.getTime()));
  } catch (error) {
    setMessage(`Could not show a browser reminder: ${error.message}`, true);
  }
}

function updateNotificationStatus() {
  if (!("Notification" in window)) {
    notificationStatus.textContent = "This browser does not support notifications.";
  } else if (!isSecureContext) {
    notificationStatus.textContent = "Browser notifications require a secure connection (HTTPS or localhost).";
  } else if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    notificationStatus.textContent =
      "This browser does not support background push. Visible reminders may still work while the app is open.";
  } else if (Notification.permission === "denied") {
    notificationStatus.textContent =
      "Notifications are blocked for this site. Allow them in the browser's site settings, then reload this page.";
  } else if (Notification.permission === "granted") {
    notificationStatus.textContent = backgroundPushEnabled
      ? "Background push reminders are enabled for this device."
      : pushConfigured
        ? "Notifications are allowed. Enable background reminders for delivery while this app is closed."
        : "Notifications are allowed, but background push is not configured on this server.";
  } else {
    notificationStatus.textContent =
      pushConfigured
        ? "Enable notifications to receive reminders while this app is open or closed."
        : "Background push requires notification permission and server-side VAPID configuration.";
  }
}

document.querySelector("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  try {
    const response = await fetch(`${API_BASE}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: form.get("username"),
        password: form.get("password"),
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      }),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "Sign in failed.");
    setSession({
      username: payload.username,
      access_token: payload.access_token,
    });
    setMessage("Signed in successfully.");
  } catch (error) {
    setMessage(error.message, true);
  }
});

document.querySelectorAll("[data-amount]").forEach((button) => {
  button.addEventListener("click", () => addToQueue(Number(button.dataset.amount)));
});

document.querySelector("#custom-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const amount = Number(document.querySelector("#custom-amount").value);
  if (!Number.isInteger(amount) || amount < 50 || amount > 2500) {
    setMessage("Enter an amount from 50 to 2,500 ml.", true);
    return;
  }
  addToQueue(amount);
});

document.querySelector("#enable-notifications").addEventListener("click", async () => {
  if (
    !("Notification" in window) ||
    !("serviceWorker" in navigator) ||
    !("PushManager" in window) ||
    !isSecureContext
  ) {
    updateNotificationStatus();
    return;
  }
  try {
    const pushStatus = await request("/push/vapid-public-key");
    pushConfigured = pushStatus.configured;
    if (!pushConfigured) {
      updateNotificationStatus();
      setMessage("Background push is not configured on this server. Set its VAPID keys first.", true);
      return;
    }
    const permission = await Notification.requestPermission();
    if (permission === "denied") {
      updateNotificationStatus();
      setMessage("Notifications are blocked. Change this site's notification permission in your browser settings.", true);
      return;
    }
    if (permission !== "granted") {
      updateNotificationStatus();
      setMessage("Notification permission was not granted.", true);
      return;
    }

    const registration = await navigator.serviceWorker.ready;
    let subscription = await registration.pushManager.getSubscription();
    if (!subscription) {
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(pushStatus.public_key),
      });
    }
    await request("/push/subscriptions", {
      method: "POST",
      body: JSON.stringify(subscription.toJSON()),
    });
    backgroundPushEnabled = true;
    updateNotificationStatus();
    setMessage("Background hydration reminders are enabled for this device.");
  } catch (error) {
    setMessage(`Could not enable background reminders: ${error.message}`, true);
  }
});

function urlBase64ToUint8Array(value) {
  const padding = "=".repeat((4 - (value.length % 4)) % 4);
  const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(base64), (character) => character.charCodeAt(0));
}

document.querySelector("#sign-out").addEventListener("click", async () => {
  try {
    const registration = await navigator.serviceWorker?.ready;
    const subscription = await registration?.pushManager?.getSubscription();
    if (subscription) {
      if (navigator.onLine && apiAvailable) {
        await request("/push/subscriptions", {
          method: "DELETE",
          body: JSON.stringify({ endpoint: subscription.endpoint }),
        });
      }
      await subscription.unsubscribe();
    }
    backgroundPushEnabled = false;
    setSession(null);
    setMessage("Signed out. Background reminders were removed from this device.");
  } catch (error) {
    setMessage(`Could not disable this device's background reminders: ${error.message}`, true);
  }
});
window.addEventListener("online", () => {
  apiAvailable = true;
  refresh();
  checkBrowserReminder();
});
window.addEventListener("offline", () => {
  if (session) {
    document.querySelector("#connection-status").textContent =
      "Offline; new drinks will be saved on this device.";
    checkBrowserReminder();
  }
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") checkBrowserReminder();
});

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("./service-worker.js").catch((error) => {
    setMessage(`Offline app setup failed: ${error.message}`, true);
  });
}
updateNotificationStatus();
setSession(session);
