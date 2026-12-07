const deskTabs = {
  checkpoint: "Retomar", context: "Contexto", routine: "Rotinas", monitor: "Monitorar",
  capture: "Capturas", decision: "Decisões", files: "Arquivos", move: "Organizar",
  alert: "Avisos", agenda: "Agenda", home: "Casa inteligente", activity: "Histórico", settings: "Configurações",
};
const templates = {
  checkpoint: [
    ["project", "Projeto"], ["next", "Próximo passo", "area"], ["decisions", "Decisões", "area"],
    ["questions", "Pendências", "area"], ["path", "Arquivo ou pasta habilitada"], ["url", "Página", "url"],
  ],
  context: [
    ["event", "Quando avisar", {folder: "Abertura de pasta", "focus-end": "Fim do foco"}],
    ["target", "Caminho da pasta"], ["quiet", "Durante o foco", {sim: "Adiar", nao: "Avisar"}],
  ],
  routine: [
    ["steps", "Uma ação por linha", "area"], ["schedule", "Horário diário opcional", "time"],
    ["event", "Também disparar por evento", {"": "Manual", folder: "Abertura de pasta", "focus-end": "Fim do foco"}],
    ["target", "Caminho da pasta"],
  ],
  monitor: [
    ["url", "Página pública", "url"], ["mode", "Acompanhar", {change: "Mudança de texto", price: "Queda de preço"}],
    ["minutes", "Intervalo em minutos", "number"],
  ],
  capture: [["text", "Trecho ou comentário", "area"], ["path", "Arquivo habilitado"], ["url", "Página", "url"]],
  decision: [["criteria", "Critérios", "area"], ["choice", "Escolha registrada", "area"],
    ["urls", "Fontes públicas, uma por linha", "area"]],
  agenda: [["start", "Início", "datetime-local"], ["end", "Fim", "datetime-local"], ["place", "Local"],
    ["notes", "Observações", "area"]],
};
const descriptions = {
  checkpoint: "Guarde o próximo passo e os materiais de um projeto para retomar em outra sessão.",
  context: "Escolha um evento. A aba Avisos explica por que o lembrete apareceu.",
  routine: "Use ações como app arquivos, site https://exemplo.com, abrir ~/Documentos/arquivo.pdf, anotar revisar orçamento ou foco 25.",
  monitor: "Receba um aviso quando o texto mudar ou o preço publicado pela página cair. Intervalo mínimo de 15 minutos.",
  capture: "Marque um trecho, uma página ou um arquivo para reencontrar em Histórico.",
  decision: "Registre critérios e fontes. Salve uma referência para comparar depois.",
};
let deskTab = "checkpoint";
let deskState = {records: [], folders: [], activity: []};
let editingRecord = null;

function button(label, fn) {
  const control = newElement("button", label);
  control.type = "button";
  control.addEventListener("click", fn);
  return control;
}

function deskStatus(value) {
  $("desk-status").textContent = value;
}

async function deskCall(route, params) {
  const response = await api("desk/" + route, params);
  return response.json();
}

function asDate(seconds) {
  if (!seconds) return "";
  const date = new Date(seconds * 1000);
  return date.toLocaleString("pt-BR", {dateStyle: "short", timeStyle: "short"});
}

function inputDate(seconds) {
  if (!seconds) return "";
  const value = new Date(seconds * 1000);
  const local = new Date(value.getTime() - value.getTimezoneOffset() * 60 * 1000);
  return local.toISOString().slice(0, 16);
}

function form(parent, schema, initial, submitText, onSubmit, cancel) {
  const element = newElement("form");
  element.className = "tool-form";
  for (const [name, label, type] of schema) {
    const field = newElement("label", label);
    let input;
    if (type === "area") input = newElement("textarea");
    else if (type && typeof type === "object") {
      input = newElement("select");
      for (const [value, title] of Object.entries(type)) {
        const option = newElement("option", title);
        option.value = value;
        input.append(option);
      }
    } else {
      input = newElement("input");
      input.type = type || "text";
    }
    input.name = name;
    if (type === "checkbox") input.checked = initial[name] === true;
    else if (initial[name] !== undefined) input.value = initial[name];
    field.append(input);
    element.append(field);
  }
  const message = newElement("p");
  message.setAttribute("role", "status");
  const submit = newElement("button", submitText);
  submit.type = "submit";
  const actions = newElement("div");
  actions.className = "tool-actions";
  actions.append(submit);
  if (cancel) actions.append(button("Cancelar", cancel));
  element.append(actions, message);
  element.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(element));
    for (const check of element.querySelectorAll("input[type=checkbox]")) data[check.name] = check.checked;
    submit.disabled = true;
    message.textContent = "Processando…";
    try {
      await onSubmit(data);
      message.textContent = "";
    } catch (error) {
      message.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  parent.append(element);
}

function editItem(item) {
  const target = $("item-form");
  target.replaceChildren(newElement("h2", item.id ? "Editar item" : "Novo item"));
  const fields = [["content", "Conteúdo", "area"]];
  if (item.kind === "memory") fields.push(["origin", "Origem"], ["scope", "Escopo"], ["expires", "Validade", "datetime-local"]);
  if (item.kind === "reminder") fields.push(["due", "Data e hora", "datetime-local"],
    ["recurrence", "Repetir", {"": "Uma vez", daily: "Diariamente", weekly: "Semanalmente"}],
    ["completed", "Concluído", "checkbox"]);
  form(target, fields, {...item, due: inputDate(item.due_at), expires: inputDate(item.expires_at),
    completed: !!item.completed}, "Salvar", async (values) => {
    const result = await deskCall("item", json({...values, kind: item.kind, id: item.id}));
    storedItems = result.items;
    drawItems();
    $("item-editor").close();
  }, () => $("item-editor").close());
  $("item-editor").showModal();
}

function details(parent, label, text) {
  if (text) {
    const line = newElement("p");
    line.append(newElement("strong", label + " "), newElement("span", text));
    parent.append(line);
  }
}

function linkTo(target, title, url) {
  if (!url || !/^https?:\/\//i.test(url)) return;
  const link = newElement("a", title || url);
  link.href = url;
  link.rel = "noopener noreferrer";
  link.target = "_blank";
  target.append(link);
}

function resultCard(parent, title) {
  const card = newElement("article");
  card.append(newElement("h3", title));
  parent.append(card);
  return card;
}

function addAction(parent, label, run, repeat = true) {
  let control;
  control = button(label, async () => {
    control.disabled = true;
    deskStatus("Processando…");
    try {
      const output = await run();
      if (repeat) await refreshDesk(false);
      deskStatus(typeof output === "string" ? output : "Concluído.");
    } catch (error) {
      deskStatus(error.message);
    } finally {
      control.disabled = false;
    }
  });
  parent.append(control);
}

function showComparison(parent, outcome) {
  const view = newElement("section");
  view.append(newElement("h3", "Comparação de evidências"));
  for (const entry of outcome.results) {
    const card = resultCard(view, entry.change);
    const current = entry.current;
    linkTo(card, current.title, current.url);
    const before = entry.before;
    details(card, "Antes", before && [before.currency, before.price].filter(Boolean).join(" "));
    details(card, "Agora", [current.currency, current.price].filter(Boolean).join(" "));
    details(card, "Trecho anterior", before?.snippet);
    details(card, "Trecho atual", current.snippet || current.error);
  }
  parent.querySelector(".comparison")?.remove();
  view.className = "comparison";
  parent.append(view);
}

function drawRecord(parent, row) {
  const data = row.data;
  const card = resultCard(parent, row.title);
  if (row.kind === "checkpoint") {
    details(card, "Projeto", data.project);
    details(card, "Próximo passo", data.next);
    details(card, "Decisões", data.decisions);
    details(card, "Pendências", data.questions);
    details(card, "Arquivo", data.path);
    linkTo(card, "Página do projeto", data.url);
    addAction(card, "Retomar", async () => (await deskCall("action", json({action: "resume", id: row.id}))).summary);
  }
  if (row.kind === "capture") {
    details(card, "Trecho", data.text);
    linkTo(card, "Abrir página", data.url);
    if (data.path) addAction(card, "Abrir arquivo", () => deskCall("open", json({path: data.path})), false);
  }
  if (row.kind === "routine") {
    details(card, "Ações", data.steps);
    details(card, "Horário diário", data.schedule);
    addAction(card, "Executar", async () => (await deskCall("action", json({action: "routine", id: row.id}))).summary);
  }
  if (row.kind === "context" || row.kind === "routine") {
    details(card, "Evento", data.event === "folder" ? "Abertura de " + data.target
      : data.event === "focus-end" ? "Fim do foco" : "");
    if (data.disabled) details(card, "Situação", "Pausado");
  }
  if (row.kind === "monitor") {
    linkTo(card, "Página acompanhada", data.url);
    details(card, "Tipo", data.mode === "price" ? "Queda de preço" : "Mudança de texto");
    details(card, "Última verificação", asDate(data.checked_at));
    details(card, "Próxima verificação", asDate(row.next_at));
    details(card, "Último preço", data.last?.price && data.last.currency + " " + data.last.price);
    details(card, "Resultado", data.error);
    addAction(card, "Verificar agora", () => deskCall("action", json({action: "monitor", id: row.id})));
  }
  if (row.kind === "decision") {
    details(card, "Critérios", data.criteria);
    details(card, "Escolha", data.choice);
    details(card, "Referência", data.checked_at ? asDate(data.checked_at) : "Ainda não registrada");
    for (const [operation, label] of [["baseline", "Salvar referência"], ["compare", "Comparar agora"]]) {
      addAction(card, label, async () => {
        const result = await deskCall("action", json({action: operation, id: row.id}));
        showComparison(card, result);
        return operation === "baseline" ? "Referência salva." : "Comparação concluída.";
      }, false);
    }
  }
  if (row.kind === "agenda") {
    details(card, "Início", asDate(new Date(data.start).getTime() / 1000));
    if (data.end) details(card, "Fim", asDate(new Date(data.end).getTime() / 1000));
    details(card, "Local", data.place);
    details(card, "Observações", data.notes);
  }
  if (row.kind === "alert") {
    details(card, "Por que apareceu", data.reason);
    if (data.done) details(card, "Situação", "Exibido");
    else details(card, "Situação", row.next_at === 0 ? "Aguardando fim do foco" : "Agendado");
    for (const [action, label] of [[data.done ? "dismiss" : "now", data.done ? "Marcar como visto" : "Avisar agora"],
      ["later", "Mais tarde"], ["disable", "Pausar esta regra"]]) {
      if (action === "disable" && !data.context_id) continue;
      addAction(card, label, () => deskCall("action", json({action, id: row.id})));
    }
  }
  if (row.kind === "move") {
    details(card, "Plano", data.state);
    for (const file of data.files) details(card, file.status, file.from + "\n→ " + file.to + (file.error ? "\n" + file.error : ""));
    if (["preview", "applying", "partial"].includes(data.state)) {
      addAction(card, "Executar plano", () => deskCall("move", json({action: "apply", id: row.id})));
    }
    if (["applied", "partial", "undo-partial", "undoing"].includes(data.state)) {
      addAction(card, "Desfazer movimentações", () => deskCall("move", json({action: "undo", id: row.id})));
    }
  }
  if (templates[row.kind]) {
    card.append(button("Editar", () => {
      editingRecord = row;
      renderDesk();
      $("desk-panel").scrollIntoView({block: "start"});
    }));
    addAction(card, "Excluir", async () => {
      if (window.confirm("Excluir este registro?")) {
        await deskCall("records/" + row.id, {method: "DELETE"});
        return "Registro excluído.";
      }
      return "Registro mantido.";
    });
  }
}

function renderSearch(parent, which) {
  const output = newElement("div");
  form(parent, [["q", which === "files" ? "Nome ou trecho do documento" : "Buscar em conversas e capturas"]], {}, "Buscar", async ({q}) => {
    const result = await deskCall(which + "?" + new URLSearchParams({q}));
    output.replaceChildren();
    if (!result.results.length) output.append(newElement("p", "Nenhum resultado."));
    for (const found of result.results) {
      const card = resultCard(output, found.title);
      details(card, found.match || "Trecho", found.path || found.summary);
      if (found.path) addAction(card, "Abrir", () => deskCall("open", json({path: found.path})), false);
      if (found.path) card.append(button("Guardar nos materiais", () => {
        deskTab = "capture";
        editingRecord = {title: found.title, data: {path: found.path}};
        renderDesk();
      }));
      linkTo(card, "Abrir página", found.url);
    }
  });
  parent.append(output);
}

function renderSettings(parent) {
  parent.append(newElement("p", "Escolha as pastas pessoais que o Teraps pode localizar, abrir e organizar. Informe um caminho por linha."));
  form(parent, [["folders", "Pastas habilitadas", "area"]], {folders: deskState.folders.join("\n")}, "Salvar pastas", async (data) => {
    await deskCall("folders", {...json(data), method: "PUT"});
    await refreshDesk(false);
  });
  const audio = resultCard(parent, "Microfone e voz");
  details(audio, "Atalho do KDE", "Meta + Shift + Y começa ou para o ditado. O texto fica pronto para revisão.");
  void deskCall("audio").then(result => {
    details(audio, "Entrada padrão", result.device);
    details(audio, "Síntese", result.neural ? "Piper · Português brasileiro" : "eSpeak NG");
  }).catch(error => details(audio, "Áudio", error.message));
  const backup = resultCard(parent, "Backup");
  addAction(backup, "Exportar backup", async () => {
    const response = await api("desk/backup");
    const blob = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = blob;
    link.download = "teraps-backup.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(blob), 1500);
  }, false);
  const restore = newElement("input");
  restore.type = "file";
  restore.accept = "application/json,.json";
  restore.setAttribute("aria-label", "Backup para restaurar");
  backup.append(restore);
  addAction(backup, "Restaurar backup", async () => {
    if (!restore.files[0]) throw new Error("Selecione um backup.");
    if (!window.confirm("Substituir os dados locais pelo conteúdo do backup?")) return "Restauração cancelada.";
    await deskCall("restore", json(JSON.parse(await restore.files[0].text())));
    window.location.reload();
  }, false);
}

function renderHome(parent) {
  const target = newElement("div");
  parent.append(target);
  void deskCall("home").then(config => {
    target.append(newElement("p", "Conecte seu servidor Home Assistant e escolha as entidades que quer controlar."));
    form(target, [["url", "Endereço do Home Assistant", "url"], ["token", "Token de acesso", "password"],
      ["entities", "Entidades autorizadas, uma por linha", "area"]],
      {url: config.url, entities: config.entities.join("\n")}, "Salvar conexão", async values => {
        await deskCall("home", {...json(values), method: "PUT"});
        renderDesk();
      });
    for (const entity of config.entities) {
      const card = resultCard(target, entity);
      for (const [action, label] of [["state", "Consultar"], ["turn_on", "Ligar"], ["turn_off", "Desligar"]]) {
        addAction(card, label, async () => {
          const {result} = await deskCall("home", json({entity, action}));
          return result.name + " · " + result.state;
        }, false);
      }
    }
  }).catch(error => deskStatus(error.message));
}

function renderDesk() {
  for (const tab of $("desk-nav").children) setPressed(tab, tab.dataset.tool === deskTab);
  const target = $("desk-panel");
  target.replaceChildren();
  if (descriptions[deskTab]) target.append(newElement("p", descriptions[deskTab]));
  if (templates[deskTab]) {
    const row = editingRecord;
    form(target, [["title", "Título"], ...templates[deskTab]],
      {minutes: "60", ...(row?.data || {}), title: row?.title, quiet: row?.data.quiet === false ? "nao" : "sim"},
      row?.id ? "Atualizar" : "Salvar", async (data) => {
        await deskCall("records", json({...data, id: row?.id, kind: deskTab}));
        editingRecord = null;
        await refreshDesk(false);
      }, row && (() => { editingRecord = null; renderDesk(); }));
  }
  if (deskTab === "files") renderSearch(target, "files");
  if (deskTab === "activity") {
    renderSearch(target, "history");
    for (const entry of deskState.activity) details(resultCard(target, entry.title), asDate(entry.created_at), entry.detail);
  }
  if (deskTab === "move") {
    target.append(newElement("p", "Simule a movimentação de arquivos por extensão entre pastas habilitadas. A simulação mostra nomes em conflito."));
    form(target, [["source", "Pasta de origem"], ["destination", "Pasta de destino"], ["suffix", "Extensão"]],
      {suffix: ".pdf"}, "Simular", async (data) => {
        await deskCall("move", json({...data, action: "preview"}));
        await refreshDesk(false);
      });
  }
  if (deskTab === "alert") {
    const focus = deskState.records.find(record => record.kind === "focus" && record.next_at * 1000 > Date.now());
    if (focus) {
      target.append(newElement("p", "Foco até " + asDate(focus.next_at)));
      addAction(target, "Encerrar foco", () => deskCall("action", json({action: "focus-end"})));
    } else {
      form(target, [["minutes", "Foco em minutos", "number"]], {minutes: 25}, "Iniciar foco", async ({minutes}) => {
        await deskCall("action", json({action: "focus", minutes: Number(minutes)}));
        await refreshDesk(false);
      });
    }
    addAction(target, "Atualizar avisos", async () => "Avisos atualizados.");
  }
  if (deskTab === "settings") renderSettings(target);
  if (deskTab === "home") renderHome(target);
  const records = deskState.records.filter(record => record.kind === deskTab);
  if (deskTab === "agenda") records.sort((left, right) => left.data.start.localeCompare(right.data.start));
  for (const record of records) drawRecord(target, record);
}

async function refreshDesk(showStatus = true) {
  if (showStatus) deskStatus("Carregando…");
  try {
    deskState = await deskCall("state");
    storedItems = deskState.items;
    renderDesk();
    if (showStatus) deskStatus("");
  } catch (error) {
    deskStatus(error.message);
  }
}

function captureSelection(title, url, fallback) {
  const selection = window.getSelection()?.toString().trim();
  deskTab = "capture";
  editingRecord = {title, data: {url, text: (selection || fallback || "").slice(0, 6000)}};
  openTab("desk");
  renderDesk();
}

for (const [key, title] of Object.entries(deskTabs)) {
  const tab = button(title, () => {
    deskTab = key;
    editingRecord = null;
    deskStatus("");
    renderDesk();
  });
  tab.dataset.tool = key;
  $("desk-nav").append(tab);
}

window.terapsReceiveDraft = async () => {
  microphoneState(false);
  try {
    const {text} = await deskCall("draft", json({}));
    if (text) {
      const current = $("input").value.trim();
      promptWith([current, text].filter(Boolean).join(" ").slice(0, 2500));
      status("Revise a transcrição e envie.");
    }
  } catch (error) {
    status(error.message);
  }
};
