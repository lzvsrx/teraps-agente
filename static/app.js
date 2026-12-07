const $ = (id) => document.getElementById(id);
const titles = {chat: "Conversa", note: "Anotações", reminder: "Lembretes", memory: "Memória", desk: "Espaço de trabalho"};
const labels = {note: "Nova anotação", reminder: "Novo lembrete", memory: "Salvar preferência"};

let activeTab = "chat";
let storedItems = [];
let busy = false;
let recording = false;
let web = false;
let readPages = false;
let automaticVoice = localStorage.getItem("teraps-voice") === "true";
let audio = null;
let audioUrl = null;
let voiceRequest = 0;


async function api(path, options = {}) {
  const response = await fetch("/api/" + path, {
    ...options,
    headers: {"X-Teraps": "local", ...options.headers},
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.error || "O serviço local não respondeu. Tente novamente.");
  }
  return response;
}

function json(body) {
  return {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
}

function status(text) {
  $("status").textContent = text;
}

function setOnline(online, ai) {
  $("connection").textContent = online ? (ai ? "IA local disponível" : "Comandos locais disponíveis") : "Serviço desconectado";
  $("connection").parentElement.dataset.online = online;
}

function setPressed(button, pressed) {
  button.setAttribute("aria-pressed", pressed);
}

function newElement(tag, text) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
}

function stopVoice() {
  voiceRequest++;
  audio?.pause();
  if (audioUrl) URL.revokeObjectURL(audioUrl);
  audio = null;
  audioUrl = null;
  $("stop-voice").hidden = true;
}

async function speak(text) {
  stopVoice();
  const request = voiceRequest;
  try {
    const response = await api("speak", json({text: text.slice(0, 4000)}));
    const wav = await response.blob();
    if (request !== voiceRequest) return;
    audioUrl = URL.createObjectURL(wav);
    audio = new Audio(audioUrl);
    $("stop-voice").hidden = false;
    audio.addEventListener("ended", stopVoice, {once: true});
    await audio.play();
  } catch (error) {
    if (request === voiceRequest) {
      stopVoice();
      status(error.message);
    }
  }
}

function addMessage({role, content, sources = []}) {
  $("welcome").hidden = true;
  const bubble = newElement("article");
  bubble.className = "bubble " + role;
  bubble.append(newElement("strong", role === "user" ? "Você" : "Teraps"), newElement("p", content));
  if (sources.length) {
    const list = newElement("ol");
    for (const source of sources) {
      const item = newElement("li");
      const link = newElement("a", source.title);
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      item.append(link);
      if (source.snippet) item.append(newElement("small", source.snippet));
      if (source.read !== undefined) item.append(newElement("small", source.read ? "Página consultada" : "Trecho do buscador"));
      if (typeof captureSelection === "function") {
        item.append(button("Guardar fonte", () => captureSelection(source.title, source.url, source.snippet)));
      }
      list.append(item);
    }
    bubble.append(list);
  }
  if (role === "assistant") {
    const listen = newElement("button", "Ouvir resposta");
    listen.type = "button";
    listen.addEventListener("click", () => speak(content));
    bubble.append(listen);
  }
  $("log").append(bubble);
  $("log").scrollTop = $("log").scrollHeight;
  return bubble;
}

function drawItems() {
  const list = $("items");
  list.replaceChildren();
  const matching = storedItems.filter((item) => item.kind === activeTab);
  if (!matching.length) list.append(newElement("p", "Nenhum item por aqui."));
  for (const item of matching) {
    const card = newElement("article");
    card.append(newElement("p", item.content));
    if (item.due_at) {
      const date = new Date(item.due_at * 1000).toLocaleString("pt-BR", {dateStyle: "short", timeStyle: "short"});
      const cadence = {daily: " · Diariamente", weekly: " · Semanalmente"}[item.recurrence] || "";
      const state = item.completed ? "Concluído" : item.notified_at ? "Entregue" : item.due_at * 1000 < Date.now() ? "Aguardando notificação" : "Agendado";
      card.append(newElement("small", date + " · " + state + cadence));
    }
    if (item.kind === "memory") {
      if (item.origin) card.append(newElement("small", "Origem · " + item.origin));
      if (item.scope) card.append(newElement("small", "Escopo · " + item.scope));
      if (item.expires_at) card.append(newElement("small", "Validade · " + new Date(item.expires_at * 1000).toLocaleString("pt-BR")));
    }
    if (typeof editItem === "function") card.append(button("Editar", () => editItem(item)));
    const remove = newElement("button", "Excluir");
    remove.type = "button";
    remove.addEventListener("click", async () => {
      if (!window.confirm("Excluir este item?")) return;
      remove.disabled = true;
      try {
        const response = await api("items/" + item.id, {method: "DELETE"});
        storedItems = (await response.json()).items;
        drawItems();
      } catch (error) {
        remove.disabled = false;
        card.append(newElement("p", error.message));
      }
    });
    card.append(remove);
    list.append(card);
  }
}

function openTab(tab) {
  activeTab = tab;
  for (const button of document.querySelectorAll("[data-tab]")) setPressed(button, button.dataset.tab === tab);
  $("title").textContent = titles[tab];
  $("chat").hidden = tab !== "chat";
  $("desk").hidden = tab !== "desk";
  $("collection").hidden = tab === "chat" || tab === "desk";
  if (tab === "desk") {
    void refreshDesk();
  } else if (tab !== "chat") {
    $("create").textContent = labels[tab];
    drawItems();
  } else {
    $("log").scrollTop = $("log").scrollHeight;
  }
}

function promptWith(text) {
  openTab("chat");
  $("input").value = text;
  $("input").focus();
}

async function send(event) {
  event.preventDefault();
  const text = $("input").value.trim();
  if (!text || busy || recording) return;
  busy = true;
  $("send").disabled = true;
  $("input").value = "";
  status(web ? "Pesquisando na internet…" : "Preparando resposta…");
  const pending = addMessage({role: "user", content: text});
  try {
    const response = await api("chat", json({text, web, read: readPages}));
    const data = await response.json();
    addMessage({role: "assistant", ...data});
    storedItems = data.items;
    if (activeTab !== "chat" && activeTab !== "desk") drawItems();
    status("");
    if (automaticVoice) void speak(data.content);
  } catch (error) {
    pending.remove();
    if (!$("log").querySelector(".bubble")) $("welcome").hidden = false;
    if (!$("input").value) $("input").value = text;
    status(error.message);
  } finally {
    busy = false;
    $("send").disabled = false;
  }
}

function microphoneState(active) {
  recording = active;
  const control = $("microphone");
  control.textContent = active ? "Parar gravação" : "Microfone";
  setPressed(control, active);
}

async function mic() {
  const control = $("microphone");
  stopVoice();
  control.disabled = true;
  try {
    const response = await api("desk/dictate", json({}));
    const result = await response.json();
    microphoneState(result.recording);
    status(result.summary);
    if (result.recording) setTimeout(updateMicrophone, 46000);
  } catch (error) {
    status(error.message);
  } finally {
    control.disabled = false;
  }
}

async function updateMicrophone() {
  try {
    const response = await api("desk/audio");
    const result = await response.json();
    microphoneState(result.recording);
    if (!result.recording && $("status").textContent === "Gravando pelo microfone padrão.") status("");
  } catch (_) {
    // The service can be restarting while the desktop stays open.
  }
}

async function refresh(initial = false) {
  try {
    const response = await api("state");
    const data = await response.json();
    setOnline(true, data.ai);
    storedItems = data.items;
    if (initial) data.messages.forEach(addMessage);
    if (activeTab !== "chat") drawItems();
  } catch (error) {
    setOnline(false);
    if (initial) status(error.message);
  }
}

for (const button of document.querySelectorAll("[data-tab]")) button.addEventListener("click", () => openTab(button.dataset.tab));
for (const button of document.querySelectorAll("[data-prompt]")) {
  button.addEventListener("click", () => {
    promptWith(button.dataset.prompt);
    if ("send" in button.dataset) $("form").requestSubmit();
  });
}
$("create").addEventListener("click", () => editItem({kind: activeTab}));
$("form").addEventListener("submit", send);
$("input").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("form").requestSubmit();
  }
});
$("web").addEventListener("click", () => {
  web = !web;
  setPressed($("web"), web);
});
$("read-pages").addEventListener("click", () => {
  readPages = !readPages;
  setPressed($("read-pages"), readPages);
});
$("stop-voice").addEventListener("click", stopVoice);
setPressed($("voice"), automaticVoice);
$("voice").addEventListener("click", () => {
  automaticVoice = !automaticVoice;
  setPressed($("voice"), automaticVoice);
  localStorage.setItem("teraps-voice", automaticVoice);
  if (!automaticVoice) stopVoice();
});
$("microphone").addEventListener("click", mic);
$("send").disabled = true;
refresh(true).finally(() => { $("send").disabled = false; });
window.addEventListener("focus", updateMicrophone);
void updateMicrophone();
setInterval(() => {
  if (!busy && activeTab === "reminder") void refresh();
}, 15000);
