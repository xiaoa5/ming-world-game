(() => {
  "use strict";

  const root = document.getElementById("mwe-root");
  const toastLayer = document.getElementById("mwe-toast-layer");
  // The optional scene owns its DOM outside root, which normal renders replace.
  // It receives public projections only and never sends a game event.
  const presentationMount = document.getElementById("mwe-presentation-root");
  const presentation = presentationMount && window.MWEPresentation
    ? window.MWEPresentation.create(presentationMount) : null;
  const deep = (value) => JSON.parse(JSON.stringify(value));
  const asArray = (value) => Array.isArray(value) ? value : [];
  const finite = (value, fallback = 0) => Number.isFinite(Number(value)) ? Number(value) : fallback;
  const esc = (value) => String(value ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#039;");
  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
  const displayNumber = (value, digits = 0) => {
    if (typeof value === "string") return value;
    if (value == null || Number.isNaN(Number(value))) return "未明";
    return Number(value).toLocaleString("zh-CN", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
  };

  const icons = {
    history: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 5h12a3 3 0 0 1 3 3v11H7a3 3 0 0 1-3-3V5Z"/><path d="M7 5v14M10 9h6M10 13h5"/></svg>',
    receipt: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M6 3h12v18l-3-2-3 2-3-2-3 2V3Z"/><path d="M9 8h6M9 12h6M9 16h4"/></svg>',
    new: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 5v14M5 12h14"/></svg>',
    scroll: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M7 4h11v15H8a3 3 0 0 1-3-3V6a2 2 0 0 1 2-2Z"/><path d="M8 16h10M9 8h6M9 11h6"/></svg>',
    battle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="m5 4 14 16M19 4 5 20M8 5l-3 3M16 5l3 3M8 19l-3-3M16 19l3-3"/></svg>',
    pin: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 21s6-5.3 6-11a6 6 0 1 0-12 0c0 5.7 6 11 6 11Z"/><circle cx="12" cy="10" r="2"/></svg>',
    army: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 20V5l12 3-12 3M5 13h12l2 7H5"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M6 6l12 12M18 6 6 18"/></svg>',
    up: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m7 14 5-5 5 5"/></svg>',
    down: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m7 10 5 5 5-5"/></svg>',
    trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M5 7h14M9 7V4h6v3M8 10v8M12 10v8M16 10v8M6 7l1 14h10l1-14"/></svg>',
    treasury: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 8h14l-1 11H6L5 8Z"/><path d="M8 8V5h8v3M9 12h6M10 16h4"/></svg>',
    wave: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M3 8c3-3 5 3 8 0s5 3 10 0M3 13c3-3 5 3 8 0s5 3 10 0M3 18c3-3 5 3 8 0s5 3 10 0"/></svg>',
    ai: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M7 8h10a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3v-6a3 3 0 0 1 3-3Z"/><path d="M12 4v4M9 14h.01M15 14h.01M9 18h6"/></svg>',
    queue: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M7 6h13M7 12h13M7 18h13"/><circle cx="3.5" cy="6" r="1"/><circle cx="3.5" cy="12" r="1"/><circle cx="3.5" cy="18" r="1"/></svg>',
    court: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 20h16M6 20V9h12v11M4 9h16L12 3 4 9Z"/><path d="M9 12v5M12 12v5M15 12v5"/></svg>',
    deliberation: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 19h16M6 17h12M8 17V9m4 8V7m4 10V9"/><path d="m5 8 7-5 7 5H5Z"/><path d="M7 21h10"/></svg>',
    chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 5h14v10H9l-4 4V5Z"/><path d="M8 9h8M8 12h5"/></svg>',
    seal: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><circle cx="12" cy="10" r="6"/><path d="m9 15-1 6 4-2 4 2-1-6"/></svg>',
  };
  const icon = (name) => icons[name] || icons.scroll;

  const REGION_POS = {
    "赫图阿拉/建州":[88,11],"沈阳/盛京":[81,19],"东江/皮岛":[87,35],"辽东/关宁":[72,31],
    "山海关":[63,38],"蓟镇":[55,35],"宣大":[44,34],"北直隶/京师":[52,47],"山东":[64,56],
    "山西":[42,49],"陕西":[31,55],"河南":[49,62],"四川":[25,73],"湖广":[43,77],
    "江淮/淮扬":[59,71],"江南/南直隶":[66,81],"福建":[75,87],"两广":[51,89],"台湾/大员":[91,88]
  };
  const SEA_REGIONS = new Set(["东江/皮岛", "台湾/大员", "福建"]);
  const HOSTILE_CONTROLLERS = new Set(["houjin", "dutch_voc"]);
  const CONTROL_LABELS = {ming: "大明", houjin: "后金", dutch_voc: "荷兰东印度公司"};
  const REGION_MODE_LABELS = {administered: "设治", controlled: "军事控制", contested: "争夺中"};

  const ui = {
    bootstrap: null,
    state: null,
    eventResult: null,
    busy: false,
    selectedRegion: "北直隶/京师",
    selectedArmy: "jingying",
    selectedTarget: "",
    actionCategory: "administrative",
    selectedAction: "",
    amount: null,
    formRegion: "",
    formArmy: "",
    formTarget: "",
    mapMode: "situation",
    campaignChoice: "",
    showReceipt: false,
    showHistory: false,
    showNewGame: false,
    showChapter: false,
    showQueue: false,
    showAI: false,
    showCourt: false,
    court: null,
    courtResult: null,
    deliberation: null,
    deliberationResult: null,
    showDeliberation: false,
    deliberationPage: "desk",
    selectedDeliberationPolicy: "",
    selectedDeliberationAction: "",
    selectedOperationRegion: "",
    selectedOperationAmount: null,
    selectedDeliberationSeat: "",
    deliberationArgumentCentral: "",
    deliberationArgumentLocal: "",
    confirmBypass: false,
    confirmBypassPolicy: "",
    lastDeliberationResultKey: "",
    busyKind: "",
    pendingDeliberationKind: "",
    deliberationBusyStartedAt: 0,
    deliberationBusyTimers: [],
    voteRevealCount: null,
    voteRevealTimers: [],
    delegation: null,
    delegationResult: null,
    showDelegation: false,
    delegationCapabilityDraft: [],
    delegationArgument: "",
    delegationConfirmation: null,
    lastDelegationResultKey: "",
    _delegationRevision: null,
    selectedCourtOffice: "内阁首辅",
    courtTab: "dialogue",
    selectedCourtProposal: 0,
    selectedPersonnelCandidate: "",
    personnelFilter: "",
    runtime: null,
    runtimeResult: null,
    dismissedChapterId: null,
    lastResultKey: "",
    nonceCounter: 0,
    pageSession: Math.random().toString(36).slice(2, 9),
  };

  function validState(state) {
    return state && state.schema?.name === "mwe.player_state" && Number(state.schema?.version) === 1;
  }

  function validCourtState(state) {
    const version = Number(state?.schema?.version);
    return state && state.schema?.name === "mwe.player_court_state" && (version === 1 || version === 2);
  }

  function validDeliberationState(state) {
    return state && state.schema?.name === "mwe.player_deliberation_state" && Number(state.schema?.version) === 3;
  }

  function validDelegationState(state) {
    return state && state.schema?.name === "mwe.player_delegation_state" && Number(state.schema?.version) === 2;
  }

  function validDelegationResult(result) {
    return result && result.schema?.name === "mwe.player_delegation_event_result" && Number(result.schema?.version) === 2;
  }

  function validDeliberationResult(result) {
    return result && result.schema?.name === "mwe.player_deliberation_event_result" && Number(result.schema?.version) === 3;
  }

  function courtVersion() {
    return Number(ui.court?.schema?.version) === 2 ? 2 : 1;
  }

  function courtV2() {
    return courtVersion() === 2;
  }

  function toast(message, kind = "ok", timeout = 3600) {
    if (!message) return;
    const node = document.createElement("div");
    node.className = `toast ${kind}`;
    node.textContent = String(message);
    toastLayer.appendChild(node);
    window.setTimeout(() => node.remove(), timeout);
  }

  function nextNonce(kind) {
    ui.nonceCounter += 1;
    const stamp = Date.now().toString(36);
    return `mwe-ui-${ui.pageSession}-r${ui.state?.revision ?? 0}-${kind}-${ui.nonceCounter}-${stamp}`.slice(0, 128);
  }

  function event(kind, payload = {}) {
    return {
      schema: { name: "mwe.player_event", version: 1 },
      event: kind,
      nonce: nextNonce(kind),
      expected_revision: Number(ui.state?.revision || 0),
      payload,
    };
  }

  function hostEvent(kind, payload = {}) {
    return {
      schema: { name: "mwe.player_host_event", version: 1 },
      event: kind,
      nonce: nextNonce(`host-${kind}`),
      payload,
    };
  }

  async function sendHost(kind, payload = {}) {
    if (ui.busy) return;
    ui.busy = true;
    render();
    try {
      await window.MWEBridge.sendEvent(hostEvent(kind, payload));
    } catch (error) {
      ui.busy = false;
      toast(`AI 设置发送失败：${error?.message || error}`, "error");
      render();
    }
  }

  function courtEvent(kind, payload = {}) {
    return {
      schema: { name: "mwe.player_court_event", version: courtVersion() },
      event: kind,
      nonce: nextNonce(`court-${kind}`),
      expected_player_revision: Number(ui.court?.player_revision ?? ui.state?.revision ?? 0),
      payload,
    };
  }

  async function sendCourt(kind, payload = {}) {
    if (ui.busy || !validCourtState(ui.court)) return;
    ui.busy = true;
    render();
    try {
      await window.MWEBridge.sendEvent(courtEvent(kind, payload));
    } catch (error) {
      ui.busy = false;
      toast(`朝堂请求发送失败：${error?.message || error}`, "error");
      render();
    }
  }

  const DELIBERATION_EVENT_KINDS = new Set([
    "deliberation_start_policy",
    "deliberation_talk_central",
    "deliberation_convene_central",
    "deliberation_resolve_vote",
    "deliberation_shelve_central",
    "deliberation_bypass_policy",
    "deliberation_start_local",
    "deliberation_talk_local",
    "deliberation_request_local",
    "deliberation_abandon_local",
    "deliberation_queue_operation",
  ]);

  function exactObject(value, keys) {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    const actual = Object.keys(value).sort();
    const expected = [...keys].sort();
    return actual.length === expected.length && actual.every((key, index) => key === expected[index]);
  }

  function boundedIdentifier(value, max = 160) {
    return typeof value === "string"
      && value.length > 0
      && value.length <= max
      && value.trim() === value
      && ![...value].some((char) => {
        const point = char.codePointAt(0);
        return point < 32 || point === 127;
      });
  }

  function validArgument(value) {
    if (typeof value !== "string" || value.length === 0 || value !== value.trim() || [...value].length > 600) return false;
    return ![...value].some((char) => {
      const point = char.codePointAt(0);
      return point < 32 || point === 127;
    });
  }

  function validRegionAmountPayload(payload) {
    return exactObject(payload, ["action_id", "operation_shape", "region", "amount"])
      && boundedIdentifier(payload.action_id)
      && payload.operation_shape === "region_amount"
      && boundedIdentifier(payload.region, 40)
      && Number.isSafeInteger(payload.amount)
      && payload.amount > 0
      && payload.amount <= 200;
  }

  function validAmountOnlyPayload(payload) {
    return exactObject(payload, ["action_id", "operation_shape", "amount"])
      && boundedIdentifier(payload.action_id)
      && payload.operation_shape === "amount_only"
      && Number.isSafeInteger(payload.amount)
      && payload.amount > 0
      && payload.amount <= 200;
  }

  function validDeliberationPayload(kind, payload) {
    if (!DELIBERATION_EVENT_KINDS.has(kind)) return false;
    if ([
      "deliberation_convene_central",
      "deliberation_resolve_vote",
      "deliberation_shelve_central",
      "deliberation_request_local",
      "deliberation_abandon_local",
    ].includes(kind)) return exactObject(payload, []);
    if (kind === "deliberation_start_policy") {
      return exactObject(payload, ["policy_id"]) && boundedIdentifier(payload.policy_id);
    }
    if (kind === "deliberation_bypass_policy") {
      return exactObject(payload, ["policy_id", "confirmed"])
        && boundedIdentifier(payload.policy_id)
        && payload.confirmed === true;
    }
    if (kind === "deliberation_talk_central") {
      return exactObject(payload, ["seat_id", "argument"])
        && boundedIdentifier(payload.seat_id)
        && validArgument(payload.argument);
    }
    if (kind === "deliberation_talk_local") {
      return exactObject(payload, ["argument"]) && validArgument(payload.argument);
    }
    if (kind === "deliberation_start_local") return validRegionAmountPayload(payload);
    if (kind === "deliberation_queue_operation") {
      return validRegionAmountPayload(payload) || validAmountOnlyPayload(payload);
    }
    return false;
  }

  function deliberationEvent(kind, payload = {}) {
    if (!validDeliberationPayload(kind, payload)) throw new TypeError("invalid deliberation event");
    const revision = ui.deliberation?.player_revision;
    if (!Number.isSafeInteger(revision) || revision < 0) throw new TypeError("invalid deliberation revision");
    return {
      schema: { name: "mwe.player_deliberation_event", version: 3 },
      event: kind,
      nonce: nextNonce(`deliberation-${kind}`),
      expected_player_revision: revision,
      payload,
    };
  }

  async function sendDeliberation(kind, payload = {}) {
    if (ui.busy || !validDeliberationState(ui.deliberation)) return;
    ui.lastDeliberationResultKey = "";
    ui.busy = true;
    ui.busyKind = kind;
    ui.pendingDeliberationKind = kind;
    ui.deliberationBusyStartedAt = Date.now();
    ui.deliberationBusyTimers.forEach((timer) => window.clearTimeout(timer));
    ui.deliberationBusyTimers = [8000, 16000, 24000].map((delay) => window.setTimeout(() => {
      if (ui.busy && ui.busyKind === kind) render();
    }, delay));
    ui.confirmBypass = false;
    render();
    try {
      await window.MWEBridge.sendEvent(deliberationEvent(kind, payload));
    } catch (_error) {
      ui.deliberationBusyTimers.forEach((timer) => window.clearTimeout(timer));
      ui.deliberationBusyTimers = [];
      ui.deliberationBusyStartedAt = 0;
      ui.busy = false;
      ui.busyKind = "";
      ui.pendingDeliberationKind = "";
      toast(kind === "deliberation_talk_central" || kind === "deliberation_talk_local"
        ? "内阁未开印，本次说辞未生效"
        : "廷议请求未能发送，请稍后重试。", "error");
      render();
    }
  }

  const DELEGATION_EVENT_KINDS = new Set([
    "delegation_issue_mandate",
    "delegation_update_capabilities",
    "delegation_issue_operational_order",
    "delegation_talk_to_holder",
    "delegation_transfer_to_current_holder",
    "delegation_revoke_mandate",
    "delegation_complete_handover",
  ]);
  const DELEGATION_MANDATE_TEMPLATE_ID = "liaodong_full_command_v1";
  const DELEGATION_OPERATIONAL_ORDER_ID = "capital_relief_v1";
  const DELEGATION_MAX_ARGUMENT = 600;

  function validDelegationPayload(kind, payload) {
    if (!DELEGATION_EVENT_KINDS.has(kind)) return false;
    if (kind === "delegation_issue_mandate") {
      return exactObject(payload, ["template_id"])
        && boundedIdentifier(payload.template_id);
    }
    if (kind === "delegation_update_capabilities") {
      if (!exactObject(payload, ["enabled_capability_ids"])) return false;
      const ids = payload.enabled_capability_ids;
      return Array.isArray(ids)
        && ids.length <= 64
        && ids.every((value) => boundedIdentifier(value))
        && new Set(ids).size === ids.length;
    }
    if (kind === "delegation_issue_operational_order") {
      return exactObject(payload, ["order_id"])
        && boundedIdentifier(payload.order_id);
    }
    if (kind === "delegation_talk_to_holder") {
      return exactObject(payload, ["argument"]) && validArgument(payload.argument);
    }
    if (kind === "delegation_transfer_to_current_holder") {
      return exactObject(payload, []);
    }
    if (["delegation_revoke_mandate", "delegation_complete_handover"].includes(kind)) {
      return exactObject(payload, ["confirmed"]) && payload.confirmed === true;
    }
    return false;
  }

  function delegationEvent(kind, payload = {}) {
    if (!validDelegationPayload(kind, payload)) throw new TypeError("invalid delegation event");
    const revision = ui.delegation?.player_revision;
    if (!Number.isSafeInteger(revision) || revision < 0) throw new TypeError("invalid delegation revision");
    return {
      schema: { name: "mwe.player_delegation_event", version: 2 },
      event: kind,
      nonce: nextNonce(`delegation-${kind}`),
      expected_player_revision: revision,
      payload,
    };
  }

  async function sendDelegation(kind, payload = {}) {
    if (ui.busy || !validDelegationState(ui.delegation)) return;
    ui.busy = true;
    ui.busyKind = kind;
    render();
    try {
      await window.MWEBridge.sendEvent(delegationEvent(kind, payload));
    } catch (error) {
      ui.busy = false;
      ui.busyKind = "";
      toast(`军镇请求发送失败：${error?.message || error}`, "error");
      render();
    }
  }

  function defaultRuntime() {
    return {
      schema: {name:"mwe.player_runtime",version:1},
      llm: {
        provider:"deterministic", configured:false, connected:false, status:"offline",
        base_url:"", model:"", timeout_s:180,
        opponent_mode:"deterministic", advisor_mode:"off", campaign_assistant:"human",
        message:"确定性离线模式", advisor_answer:"", campaign_advice:""
      }
    };
  }

  async function send(kind, payload = {}) {
    if (ui.busy || !ui.state) return;
    if (kind === "new_game") {
      presentation?.reset();
      ui.formRegion = "";
      ui.amount = null;
    }
    ui.busy = true;
    render();
    try {
      await window.MWEBridge.sendEvent(event(kind, payload));
    } catch (error) {
      ui.busy = false;
      toast(`事件发送失败：${error?.message || error}`, "error");
      render();
    }
  }

  function reconcileState() {
    const state = ui.state;
    if (!state) return;
    const regions = asArray(state.map?.regions);
    const armies = asArray(state.map?.armies);
    const regionSelectionWasValid = regions.some((row) => row.id === ui.selectedRegion);
    if (!regionSelectionWasValid) ui.selectedRegion = regions[0]?.id || "";
    const preserveExplicitRegion = regionSelectionWasValid && ui.selectedArmy === "";
    if (!preserveExplicitRegion && !armies.some((row) => row.id === ui.selectedArmy && row.commandable)) {
      ui.selectedArmy = armies.find((row) => row.commandable)?.id || "";
    }
    const actions = asArray(state.commands?.actions);
    if (!actions.some((row) => row.action_id === ui.selectedAction && row.category === ui.actionCategory)) {
      ui.selectedAction = actions.find((row) => row.category === ui.actionCategory)?.action_id || actions[0]?.action_id || "";
      ui.amount = null;
      if (!actions.some((row) => row.category === ui.actionCategory)) ui.actionCategory = actions[0]?.category || "administrative";
    }
    const action = currentAction();
    if (action) reconcileForm(action);
    if (state.campaign) {
      const options = asArray(state.campaign.options);
      const campaignChanged = state.campaign.campaign_id !== ui._campaignId;
      const choiceStillValid = options.some((option) => option.id === ui.campaignChoice);
      // A campaign keeps the same campaign_id while moving through day/phase
      // nodes.  Never retain a choice that belonged to the previous option set.
      if (campaignChanged || !choiceStillValid) {
        ui.campaignChoice = options[0]?.id || "";
      }
      ui._campaignId = state.campaign.campaign_id;
    } else {
      ui.campaignChoice = "";
      ui._campaignId = "";
    }
    const chapter = state.chapter;
    const chapterCompleted = chapter?.status === "completed";
    if (!chapterCompleted) ui.dismissedChapterId = null;
    const atChapterEnd = state.calendar?.month === (chapter?.target_month ?? state.calendar?.chapter_target_month);
    ui.showChapter = Boolean(state.outcome)
      || (chapterCompleted && atChapterEnd && ui.dismissedChapterId !== chapter.id);
    reconcileCourt();
    reconcileDeliberation();
    reconcileDelegation();
  }

  function delegationChecklist() {
    return asArray(ui.delegation?.capability_checklist).filter((row) => (
      row && boundedIdentifier(row.capability_id)
    ));
  }

  function delegationCapabilitySet() {
    const raw = ui.delegation?.capabilities;
    const kinds = Array.isArray(raw) ? raw : asArray(raw?.event_kinds);
    return new Set(kinds.filter((kind) => DELEGATION_EVENT_KINDS.has(kind)));
  }

  function delegationOfficeGuidance(office) {
    if (office?.status === "filled") {
      return {label:"督师已任职", holder:safePublicText(office.holder_name, "在任者姓名未公开", 80)};
    }
    if (office?.status === "vacant") return {label:"督师官职空缺", holder:"尚无在任督师"};
    return {label:"督师任职状态无法确认", holder:"任职人未确认"};
  }

  function delegationMandateGuidance(mandate) {
    const states = {
      none: ["尚未签发军政委任", "任职不等于取得军政委任；签发后再查看实际军队编属。"],
      active: ["军政委任有效", "督师按现有授权指挥所属军队；临时军令另列。"],
      stale_holder: ["军政委任待处理", "任职已变化，原委任不会自动转授；查看人事与下方可办理事项。"],
      revoked_pending_handover: ["委任已撤销，交接尚未完成", "撤销不会立即恢复直接指挥；军队仍需完成交接。"],
      handover_complete: ["委任交接完成", "此项委任交接已完成；具体行动仍需符合当前条件。"],
    };
    const [label, detail] = Object.hasOwn(states, mandate?.status)
      ? states[mandate.status] : ["军政委任状态无法确认", "当前委任信息暂不可用，不能据此判断权限。"];
    const control = mandate?.direct_control_blocked === true
      ? "当前军队编属仍有委任限制，不能由御前直接下令。请查看下方公开编属。"
      : mandate?.direct_control_blocked === false
        ? "未显示此项委任限制；不代表所有军队或行动均可直接指挥。"
        : "当前委任对直接指挥的限制无法确认。";
    return {label, detail, control};
  }

  function delegationOrderGuidance(order) {
    const states = {
      none: ["尚无临时军令", "临时军令与军政委任分别管理；没有临时军令不等于所属军队停止行动。"],
      active: ["临时军令执行中", "督师按当前任务与军政委任范围判断行动。"],
      returning: ["临时军令回防中", "回防目的地仅按当前公开任务信息显示。"],
      closed: ["临时军令已结案", "临时军令结案不会自动解除军队编属；直接指挥仍以当前限制为准。"],
    };
    const known = Object.hasOwn(states, order?.status);
    const [label, detail] = known ? states[order.status]
      : ["临时军令状态无法确认", "当前任务信息暂不可用，不能判断是否已签发或结案。"];
    return {label, detail, title:known && order.status !== "none"
      ? safePublicText(order.title, "任务名称未公开", 120) : label};
  }

  function directControlGuidance(row) {
    // Authority belongs to this exact public row, never its name or location.
    const delegated = row?.blocked_code === "delegated_command_active"
      && (row.enabled === false || row.direct_control_blocked === true);
    const title = delegated ? "军政委任限制直接下令"
      : row?.blocked_code === "transport_source_exhausted" ? "驿传已裁尽" : "当前操作不可用";
    const message = safePublicText(row?.blocked_message,
      delegated ? "此对象的直接下令受委任限制，可查看军政委任与当前可办理事项。"
        : "当前不可用，具体原因尚未公开。", 320);
    return {delegated, title, message};
  }

  function delegationConfirmationCurrent(pending) {
    return pending && validDelegationState(ui.delegation)
      && ["delegation_revoke_mandate", "delegation_complete_handover"].includes(pending.kind)
      && Number.isSafeInteger(pending.revision) && pending.revision >= 0
      && pending.revision === ui.delegation.player_revision
      && pending.revision === ui.state?.revision
      && delegationCapabilitySet().has(pending.kind);
  }

  function reconcileDelegation() {
    if (ui.delegationConfirmation && !delegationConfirmationCurrent(ui.delegationConfirmation)) {
      ui.delegationConfirmation = null;
    }
    if (!validDelegationState(ui.delegation)) return;
    const checklist = delegationChecklist();
    const marker = [
      Number(ui.delegation.player_revision),
      ui.delegation.mandate?.status,
      ...checklist.map((row) => `${row.capability_id}:${row.enabled === true}`),
    ].join("|");
    if (ui._delegationRevision === marker) return;
    ui._delegationRevision = marker;
    ui.delegationCapabilityDraft = checklist
      .filter((row) => row.enabled === true)
      .map((row) => row.capability_id)
      .sort();
  }

  function reconcileDeliberation() {
    if (!validDeliberationState(ui.deliberation)) return;
    const policies = deliberationPolicies();
    const actions = deliberationActions();
    const centralPolicy = boundedIdentifier(ui.deliberation.central_deliberation?.policy_id)
      ? ui.deliberation.central_deliberation.policy_id
      : "";
    if (!policies.some((policy) => policy.policy_id === ui.selectedDeliberationPolicy)) {
      ui.selectedDeliberationPolicy = policies.find((policy) => policy.policy_id === centralPolicy)?.policy_id
        || policies[0]?.policy_id
        || "";
    }
    if (ui._deliberationPolicyId !== ui.selectedDeliberationPolicy) {
      ui.deliberationArgumentCentral = "";
      ui.confirmBypass = false;
      ui.confirmBypassPolicy = "";
      ui._deliberationPolicyId = ui.selectedDeliberationPolicy;
    }
    if (!actions.some((action) => action.action_id === ui.selectedDeliberationAction)) {
      ui.selectedDeliberationAction = actions.find((action) => action.action_id === "land_survey")?.action_id
        || actions.find((action) => action.implementation_status === "active")?.action_id
        || actions[0]?.action_id
        || "";
    }
    const seats = asArray(ui.deliberation.central_deliberation?.seats);
    if (!seats.some((seat) => seat.seat_id === ui.selectedDeliberationSeat)) {
      ui.selectedDeliberationSeat = seats[0]?.seat_id || "";
    }
    reconcileOperationSelection();
  }

  function reconcileCourt() {
    if (!validCourtState(ui.court)) return;
    const offices = asArray(ui.court.offices);
    const serverSelected = courtV2()
      ? (ui.court.personnel?.selected_office_id || ui.court.selected_capabilities?.office_id)
      : ui.court.selected_capabilities?.office_id;
    if (serverSelected && offices.some((office) => office.office_id === serverSelected)) {
      ui.selectedCourtOffice = serverSelected;
    }
    if (!offices.some((office) => office.office_id === ui.selectedCourtOffice)) {
      ui.selectedCourtOffice = offices.find((office) => office.can_dialogue)?.office_id || offices[0]?.office_id || "";
    }
    const current = offices.find((office) => office.office_id === ui.selectedCourtOffice);
    if (ui._courtOfficeId !== ui.selectedCourtOffice) {
      const facts = asArray(ui.court.briefing?.facts);
      ui.courtTab = courtV2() && current?.vacant
        ? "personnel"
        : courtV2() && current?.kind === "military" && (ui.court.briefing?.own_army || facts.length)
          ? "briefing"
          : "dialogue";
      ui.personnelFilter = "";
      ui._courtOfficeId = ui.selectedCourtOffice;
    }
    const proposals = asArray(ui.court.ticket?.proposals);
    if (!proposals.some((proposal) => proposal.proposal_index === ui.selectedCourtProposal)) {
      ui.selectedCourtProposal = proposals.find((proposal) => proposal.recommended)?.proposal_index ?? proposals[0]?.proposal_index ?? 0;
    }
    const candidates = asArray(ui.court.personnel?.candidates);
    if (!candidates.some((candidate) => candidate.character_id === ui.selectedPersonnelCandidate)) {
      ui.selectedPersonnelCandidate = candidates.find((candidate) => candidate.eligible)?.character_id || candidates[0]?.character_id || "";
    }
  }

  function handleEventResult(result) {
    if (!result) return;
    const key = `${result.revision_before}:${result.revision_after}:${result.accepted}:${result.duplicate}:${result.error_code}:${result.message}`;
    if (key === ui.lastResultKey) return;
    ui.lastResultKey = key;
    ui.busy = false;
    if (result.duplicate) toast("重复请求已安全忽略。", "ok");
    else if (!result.accepted) toast(result.message || result.error_code || "请求未被接受。", "error", 5200);
    else toast(result.message || "旨意已受理。", "ok");
  }

  function handleRuntimeResult(result) {
    if (!result) return;
    ui.busy = false;
    if (result.runtime_state) ui.runtime = deep(result.runtime_state);
    if (result.accepted === false) toast(result.message || result.error_code || "AI 设置未被接受。", "error", 5200);
    else if (result.message) toast(result.message, "ok");
  }

  function handleCourtResult(result) {
    if (!result) return;
    ui.busy = false;
    if (result.duplicate) toast("重复朝堂请求已安全忽略。", "ok");
    else if (!result.accepted) toast(result.message || result.error_code || "朝堂请求未被接受。", "error", 5200);
    else toast(result.message || "朝堂奏对已受理。", "ok");
  }

  function handleDeliberationResult(result) {
    if (!result) return;
    const pendingKind = ui.pendingDeliberationKind;
    ui.deliberationBusyTimers.forEach((timer) => window.clearTimeout(timer));
    ui.deliberationBusyTimers = [];
    ui.deliberationBusyStartedAt = 0;
    ui.busy = false;
    ui.busyKind = "";
    ui.pendingDeliberationKind = "";
    const key = [
      result.player_revision_before,
      result.player_revision_after,
      result.accepted,
      result.applied,
      result.duplicate,
      result.message,
      result.fallback,
    ].join(":");
    if (key === ui.lastDeliberationResultKey) return;
    ui.lastDeliberationResultKey = key;
    ui.voteRevealTimers.forEach((timer) => window.clearTimeout(timer));
    ui.voteRevealTimers = [];
    const voteCount = asArray(result.staging_events).filter((row) => row?.kind === "vote_cast").length;
    const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches === true;
    if (result.duplicate === true || voteCount === 0 || reducedMotion) {
      ui.voteRevealCount = null;
    } else {
      ui.voteRevealCount = 0;
      ui.voteRevealTimers = Array.from({length: voteCount}, (_, index) => window.setTimeout(() => {
        ui.voteRevealCount = index + 1;
        render();
        if (index + 1 === voteCount) {
          ui.voteRevealTimers.push(window.setTimeout(() => { ui.voteRevealCount = null; render(); }, 420));
        }
      }, 260 * (index + 1)));
    }
    if (result.applied === true && pendingKind === "deliberation_talk_central") ui.deliberationArgumentCentral = "";
    if (result.applied === true && pendingKind === "deliberation_talk_local") ui.deliberationArgumentLocal = "";
    if (result.duplicate) {
      toast("重复廷议请求已安全忽略。", "ok");
    } else if (result.fallback === true && result.applied === true) {
      toast("此说尚不足以改变判断", "notice", 5600);
    } else if (result.applied === true || result.accepted === true) {
      toast(safePublicText(result.message, "廷议状态已由中枢更新。", 320), "ok");
    } else if (pendingKind === "deliberation_talk_central" || pendingKind === "deliberation_talk_local") {
      toast("内阁未开印，本次说辞未生效", "error", 5600);
    } else {
      toast(safePublicText(result.message, "廷议请求未被接受。", 320), "error", 5600);
    }
  }

  function handleDelegationResult(result) {
    if (!result) return;
    const pendingKind = ui.busyKind;
    ui.busy = false;
    ui.busyKind = "";
    const key = [
      result.player_revision_before,
      result.player_revision_after,
      result.accepted,
      result.applied,
      result.duplicate,
      result.error_code,
      result.message,
    ].join(":");
    if (key === ui.lastDelegationResultKey) return;
    ui.lastDelegationResultKey = key;
    if (result.applied === true && pendingKind === "delegation_talk_to_holder") {
      ui.delegationArgument = "";
    }
    if (result.duplicate === true) {
      toast("重复军镇请求已安全忽略。", "ok");
    } else if (result.applied === true) {
      toast(
        safePublicText(result.message, "军镇状态已按安全回退结果更新。", 320),
        result.fallback === true ? "notice" : "ok",
        result.fallback === true ? 5600 : 3200,
      );
    } else if (result.accepted === false) {
      toast(safePublicText(result.message, result.error_code || "军镇请求未被接受。", 320), "error", 5600);
    } else {
      toast(safePublicText(result.message, "军镇状态已由后端更新。", 320), "ok");
    }
  }

  function currentAction() {
    return asArray(ui.state?.commands?.actions).find((row) => row.action_id === ui.selectedAction) || null;
  }

  function choiceEnabled(row) {
    return typeof row === "string" || row?.enabled !== false;
  }

  function actionArmy(action, armyId = ui.formArmy || ui.selectedArmy) {
    const rows = asArray(action?.armies);
    const selected = rows.find((row) => row.army_id === armyId);
    return (selected && choiceEnabled(selected) ? selected : null)
      || rows.find(choiceEnabled)
      || selected
      || rows[0]
      || null;
  }

  function actionRegions(action) {
    if (!asArray(action.field_requirements).includes("army")) return asArray(action.regions);
    return asArray(actionArmy(action)?.reachable_regions).map((id) => ({region_id: id, label: id}));
  }

  function formRegion(rows) {
    const enabled = rows.filter(choiceEnabled);
    return ui.formRegion || enabled.find((row) => row.region_id === ui.selectedRegion)?.region_id
      || enabled[0]?.region_id || "";
  }

  function amountLimit(action) {
    return Math.max(0, Math.floor(finite(action.suggested_max_amount, 0)));
  }

  function amountPresets(action) {
    const max = amountLimit(action);
    const options = asArray(action.amount_options);
    return [...new Set(options.length ? options : [10, 20, 30, max])]
      .filter((n) => Number.isInteger(n) && n >= 1 && n <= max);
  }

  function formAmount(action) {
    return ui.amount ?? amountPresets(action)[0] ?? 0;
  }

  function reconcileForm(action) {
    const requirements = new Set(asArray(action.field_requirements));
    if (requirements.has("army")) {
      const enabledArmies = asArray(action.armies).filter(choiceEnabled);
      if (!enabledArmies.some((row) => row.army_id === ui.formArmy)) {
        ui.formArmy = enabledArmies.find((row) => row.army_id === ui.selectedArmy)?.army_id || enabledArmies[0]?.army_id || "";
      }
    }
    if (requirements.has("target")) {
      const targets = asArray(actionArmy(action)?.attack_targets);
      if (!targets.some((row) => row.army_id === ui.formTarget)) ui.formTarget = targets[0]?.army_id || "";
    }
  }

  function actionPayload(action) {
    if (!action) return null;
    const payload = { action_id: action.action_id };
    const requirements = new Set(asArray(action.field_requirements));
    if (requirements.has("army")) {
      const army = asArray(action.armies).find((row) => row.army_id === ui.formArmy);
      if (!army || !choiceEnabled(army)) return null;
      payload.army = ui.formArmy;
    }
    if (requirements.has("region")) {
      const rows = actionRegions(action);
      const regionId = formRegion(rows);
      if (!rows.some((row) => row.region_id === regionId && choiceEnabled(row))) return null;
      payload.region = regionId;
    }
    if (requirements.has("target")) {
      if (!ui.formTarget) return null;
      payload.target = ui.formTarget;
    }
    if (requirements.has("amount")) {
      const amount = formAmount(action);
      if (!Number.isInteger(amount) || amount < 1 || amount > amountLimit(action)) return null;
      payload.amount = amount;
    }
    return payload;
  }

  function severityClass(severity) {
    const value = String(severity || "notice").toLowerCase();
    if (value.includes("danger") || value.includes("critical")) return "severity-danger";
    if (value.includes("warn")) return "severity-warning";
    return "severity-notice";
  }

  function bandClass(value) {
    const text = String(value ?? "").toLowerCase();
    if (["极高", "大乱", "失控", "critical", "high"].some((x) => text.includes(x))) return "danger";
    if (["不稳", "骚动", "medium", "warning", "困"].some((x) => text.includes(x))) return "warning";
    if (["平静", "尚安", "low", "无"].some((x) => text.includes(x))) return "ok";
    return "";
  }

  function historyTitle(row) {
    if (row.kind === "campaign") return row.choice_label || "战役决断";
    const commands = asArray(row.commands);
    return commands.length ? commands.join("；") : `第 ${row.month_after ?? row.execution_month ?? "—"} 月月结`;
  }

  function headerHtml() {
    const s = ui.state, chapter = s.chapter || {}, calendar = s.calendar || {}, resources = s.resources || {};
    const liao = resources.liao || {}, consensus = resources.consensus || {};
    const dushiClaim = liao.central_dushi_budget_claim || {};
    const chapterTarget = chapter.target_month ?? calendar.chapter_target_month;
    const inLongRun = calendar.month > chapterTarget
      || (chapter.status === "completed" && ui.dismissedChapterId === chapter.id);
    const progress = clamp(finite(calendar.chapter_progress, 0), 0, 1) * 100;
    const receiptBadge = s.receipt ? '<span class="receipt-dot">新</span>' : "";
    const queue = s.queue || {items:[],estimated_total_cost:0,blockers:[]};
    const queueCount = asArray(queue.items).length;
    const blockers = asArray(queue.blockers);
    const canExecute = Boolean(s.capabilities?.execute_month) && !ui.busy;
    const executeLabel = blockers.length ? blockers[0].message : queueCount ? "执行本月" : "空过本月";
    const llm = (ui.runtime || defaultRuntime()).llm || {};
    const aiLabel = llm.connected ? `AI · ${llm.model || "已连接"}` : llm.provider === "openai_compatible" ? "AI · 待连接" : "AI · 离线";
    const courtTicketDrafted = ui.court?.ticket?.status === "drafted";
    const personnelPending = asArray(ui.court?.personnel?.pending_orders).length;
    const majorBriefing = asArray(ui.court?.briefing?.facts).filter((fact) => fact.importance === "major").length;
    const courtNotice = courtTicketDrafted ? "有票待批" : personnelPending ? `人事 ${personnelPending}` : majorBriefing ? `军报 ${majorBriefing}` : "";
    const deliberationReady = validDeliberationState(ui.deliberation);
    const deliberationNotice = deliberationReady
      ? knownLabel(SAFE_CENTRAL_PHASE, ui.deliberation.central_deliberation?.phase, "")
      : "";
    const delegationReady = validDelegationState(ui.delegation);
    const delegationNotice = delegationReady
      ? delegationMandateGuidance(ui.delegation.mandate).label
      : "";
    return `<header class="header">
      <div class="brand"><img src="assets/crest-ming.svg" alt=""><div><div class="eyebrow">MING WORLD ENGINE</div><h1>大明中枢案牍</h1><p>${esc(calendar.date_label || "—")} · ${esc(s.run?.scenario_label || s.run?.scenario_id || "")}</p></div></div>
      <div class="metrics">
        <div class="chapter-metric">
          ${inLongRun
            ? `<div class="k">长局</div><div class="v">第 ${displayNumber(calendar.month)} 回合</div>`
            : `<div class="chapter-line"><span class="chapter-title">${esc(chapter.title || "本章")}</span><span class="chapter-count">${displayNumber(calendar.month)}/${displayNumber(chapterTarget)}</span></div><div class="progress"><span style="width:${progress}%"></span></div>`}
        </div>
        <div class="metric ${finite(resources.treasury) < 30 ? "danger" : finite(resources.treasury) < 100 ? "warning" : ""}"><div class="k">国库</div><div class="v">${displayNumber(resources.treasury,1)}</div><div class="h">银两</div></div>
        <div class="metric liao-payroll ${bandClass(liao.pressure)}" data-ui="liao-payroll"><div class="k">辽东军情 · 压力 ${displayNumber(liao.pressure,1)}</div><div class="liao-account-lines"><span data-ui="liao-central-dushi-arrears">督师预算欠项 <b>${displayNumber(dushiClaim.arrears,1)}</b></span><span data-ui="liao-frontier-army-arrears">边军实际积欠 <b>${displayNumber(liao.frontier_army_operational_arrears,1)}</b></span><span>月饷实付 / 应付 <b>${displayNumber(dushiClaim.actual_paid,1)} / ${displayNumber(dushiClaim.monthly_due,1)}</b></span></div><div class="h">两笔欠饷联动，不可相加</div></div>
        <div class="metric ${bandClass(consensus.orthodoxy)}"><div class="k">正统</div><div class="v">${displayNumber(consensus.orthodoxy,1)}</div><div class="h">朝局基线</div></div>
        <div class="metric ${bandClass(consensus.reform)}"><div class="k">改革</div><div class="v">${displayNumber(consensus.reform,1)}</div><div class="h">变法势能</div></div>
        <div class="metric ${asArray(s.alerts).length ? "warning" : "ok"}"><div class="k">危机</div><div class="v">${asArray(s.alerts).length}</div><div class="h">待处理</div></div>
      </div>
      <div class="header-actions">
        <button class="header-queue" data-ui="queue" aria-label="查看本月旨意"><span>${icon("queue")}</span><b>旨意 ${queueCount}</b><small>预计 ${displayNumber(queue.estimated_total_cost,1)}</small></button>
        <button class="primary header-execute" data-ui="execute" ${canExecute?"":"disabled"}>${esc(executeLabel)}</button>
        <button class="court-status-btn ${courtNotice ? "attention" : ""}" data-ui="court" aria-label="进入御前朝堂">${icon("court")}<span>朝堂</span>${courtNotice ? `<small>${esc(courtNotice)}</small>` : ""}</button>
        <button class="deliberation-status-btn ${deliberationNotice ? "attention" : ""}" data-ui="deliberation" aria-label="进入中央廷议与地方协作" ${deliberationReady ? "" : "disabled"}>${icon("deliberation")}<span>廷议</span>${deliberationNotice ? `<small>${esc(deliberationNotice)}</small>` : ""}</button>
        <button class="delegation-status-btn ${ui.delegation?.mandate?.direct_control_blocked ? "attention" : ""}" data-ui="delegation" aria-label="进入军镇与督师治理" ${delegationReady ? "" : "disabled"}>${icon("army")}<span>军镇 / 督师</span>${delegationNotice ? `<small>${esc(delegationNotice)}</small>` : ""}</button>
        <button class="ai-status-btn ${llm.connected?"connected":""}" data-ui="llm-settings" aria-label="AI 与模型设置">${icon("ai")}<span>${esc(aiLabel)}</span></button>
        <button class="icon-btn" data-ui="receipt" aria-label="查看月结">${icon("receipt")}${receiptBadge}</button>
        <button class="icon-btn" data-ui="history" aria-label="查看史册">${icon("history")}</button>
        <button class="icon-btn" data-ui="new-game" aria-label="新开一局">${icon("new")}</button>
      </div>
    </header>`;
  }

  function leftRailHtml() {
    const s = ui.state, chapter = s.chapter || {};
    const alerts = asArray(s.alerts);
    const history = asArray(s.history).slice(-7).reverse();
    return `<aside class="left">
      <section class="dark-card mission"><div class="section-head"><div><div class="section-kicker">CURRENT CHAPTER</div><div class="section-title">御前目标</div></div><span class="badge">${esc(s.calendar?.chapter_status || "active")}</span></div><h2>${esc(chapter.title || "崇祯初政")}</h2><p>${esc(chapter.subtitle || "")}</p><ul class="goals">${asArray(chapter.goal_text).slice(0,4).map((g)=>`<li>${esc(g)}</li>`).join("")}</ul></section>
      <section class="dark-card"><div class="section-head"><div><div class="section-kicker">ALERTS</div><div class="section-title">奏报与危机</div></div><span class="badge">${alerts.length}</span></div><div class="alerts">${alerts.length ? alerts.map((a)=>`<button class="alert ${severityClass(a.severity)}" data-alert="${esc(a.code)}"><span class="alert-dot"></span><span class="alert-label">${esc(a.label)}</span><span class="alert-level">${esc(a.severity)}</span></button>`).join("") : '<div class="empty">本月尚无紧急奏报。</div>'}</div></section>
      <section class="dark-card history-card"><div class="section-head"><div><div class="section-kicker">CHRONICLE</div><div class="section-title">近月史册</div></div><button class="text-btn" data-ui="history">展开</button></div><div class="history-list">${history.length ? history.map((row)=>`<div class="history-row"><div class="history-icon">${icon(row.kind === "campaign" ? "battle" : "scroll")}</div><div><div class="history-title">${esc(historyTitle(row))}</div><div class="history-meta">${row.kind === "campaign" ? `第 ${esc(row.execution_month)} 月 · ${esc(row.status || "")}` : `第 ${esc(row.execution_month)} → ${esc(row.month_after)} 月 · 支出 ${displayNumber(row.spent,1)}`}</div></div></div>`).join("") : '<div class="empty">史册尚未落笔。</div>'}</div></section>
    </aside>`;
  }

  function regionControllerClass(region) {
    const controller = String(region.controller_id || "neutral");
    if (controller === "ming" || controller === "guanning" || controller === "dongjiang_command") return "ming";
    if (controller === "houjin") return "houjin";
    if (controller === "dutch_voc") return "dutch_voc";
    if (controller.includes("rebel")) return "rebel";
    return "neutral";
  }

  function mapHtml() {
    const regions = asArray(ui.state.map?.regions);
    const armies = asArray(ui.state.map?.armies);
    const byId = new Map(regions.map((row) => [row.id, row]));
    const edges = [];
    const seen = new Set();
    regions.forEach((region) => asArray(region.neighbors).forEach((neighbor) => {
      if (!byId.has(neighbor)) return;
      const key = [region.id, neighbor].sort().join("|");
      if (seen.has(key)) return;
      seen.add(key);
      const [ax, ay] = REGION_POS[region.id] || [50,50], [bx, by] = REGION_POS[neighbor] || [50,50];
      const sea = SEA_REGIONS.has(region.id) && SEA_REGIONS.has(neighbor) || region.id === "台湾/大员" || neighbor === "台湾/大员";
      const frontier = HOSTILE_CONTROLLERS.has(region.controller_id) !== HOSTILE_CONTROLLERS.has(byId.get(neighbor).controller_id);
      edges.push(`<path class="edge ${sea ? "sea" : frontier ? "frontier" : ""}" d="M${ax*10} ${ay*7} Q${(ax+bx)*5} ${(ay+by)*3.5-8} ${bx*10} ${by*7}"/>`);
    }));
    const regionNodes = regions.map((region) => {
      const [x,y] = REGION_POS[region.id] || [50,50];
      const selected = region.id === ui.selectedRegion ? "selected" : "";
      const dangerText = `${String(region.unrest_band || "")} ${String(region.rebel_band || "")}`;
      const danger = String(region.mode).includes("contested") || ["大乱","已成势","极高"].some((t)=>dangerText.includes(t));
      const badge = String(region.mode).includes("contested") ? "战" : String(region.rebel_band).includes("成势") ? "寇" : danger ? "急" : "";
      return `<g class="region ${regionControllerClass(region)} ${selected}" transform="translate(${x*10} ${y*7})" data-region="${esc(region.id)}"><circle class="halo" r="28"/><circle class="ring" r="18"/><circle class="core" r="10"/>${badge?`<circle class="node-badge" cx="18" cy="-17" r="9"/><text class="node-badge-text" x="18" y="-14">${badge}</text>`:""}<text class="region-label" y="35">${esc(region.label || region.id)}</text></g>`;
    }).join("");
    const grouped = new Map();
    armies.forEach((army) => { if (!grouped.has(army.location)) grouped.set(army.location, []); grouped.get(army.location).push(army); });
    const armyNodes = [];
    grouped.forEach((rows, regionId) => {
      const [x,y] = REGION_POS[regionId] || [50,50];
      rows.forEach((army,index) => {
        const ox = -12 + (index%3)*13, oy = 21 + Math.floor(index/3)*13;
        const relation = army.relation_to_player || "neutral";
        const selected = army.id === ui.selectedArmy || army.id === ui.selectedTarget ? "selected" : "";
        armyNodes.push(`<g class="army ${relation} ${selected}" transform="translate(${x*10+ox} ${y*7+oy})" data-army="${esc(army.id)}"><circle r="8.5"/><text y=".5">${relation === "friendly" ? "明" : relation === "hostile" ? "敌" : "军"}</text></g>`);
      });
    });
    const selectedRegion = regions.find((row)=>row.id===ui.selectedRegion);
    return `<main class="map"><div class="map-toolbar"><div class="map-caption"><strong>大明战略舆图</strong><span>点击州域或军队，右侧生成合法旨意</span></div><div class="map-tabs">${[["situation","态势"],["civil","民情"],["military","军务"]].map(([id,label])=>`<button class="map-tab ${ui.mapMode===id?"active":""}" data-map-mode="${id}">${label}</button>`).join("")}</div></div><svg class="map-svg" viewBox="0 0 1000 700" aria-label="大明战略地图"><g>${edges.join("")}</g><g>${regionNodes}</g><g>${armyNodes.join("")}</g></svg><div class="map-legend"><div class="legend-items"><span class="legend-item"><i class="legend-dot ming"></i>明方</span><span class="legend-item"><i class="legend-dot hostile"></i>敌对</span><span class="legend-item"><i class="legend-dot rebel"></i>流寇</span><span class="legend-item"><i class="legend-dot selected"></i>当前选择</span></div><div class="map-selection">${selectedRegion ? `${esc(selectedRegion.label)} · ${esc(knownLabel(REGION_MODE_LABELS, selectedRegion.mode, "管辖未明"))} · 民情 ${esc(selectedRegion.unrest_band)}` : "未选区域"}</div></div></main>`;
  }

  function selectionHtml() {
    const region = asArray(ui.state.map?.regions).find((row)=>row.id===ui.selectedRegion);
    const army = asArray(ui.state.map?.armies).find((row)=>row.id===ui.selectedArmy);
    const regionRows = region ? [["民变",region.unrest_band],["流寇",region.rebel_band],["民困",region.misery_band],["残破",region.devastation_band],["驻军",region.garrison_manpower]] : [];
    if (region?.transport_cut_status) {
      regionRows.push(
        ["驿传", region.transport_cut_status === "available" ? "尚可裁" : "已裁尽"],
        ["剩余次数", region.transport_cut_remaining_uses],
        ["剩余节余", region.transport_cut_remaining_savings],
      );
    }
    const selected = army?.commandable ? { kind:"army", title:army.name, sub:`${army.location} · ${army.status}`, rows:[["兵力",army.manpower],["士气",army.morale],["补给",army.supply],["训练",army.training],["装备",army.equipment]] } : region ? { kind:"region", title:region.label, sub:`${knownLabel(CONTROL_LABELS, region.controller_id, "其他势力")} · ${knownLabel(REGION_MODE_LABELS, region.mode, "管辖未明")}`, rows:regionRows } : null;
    if (!selected) return `<section class="dark-card selection-card"><div class="empty">点击地图选择地区或军队。</div></section>`;
    const transportMessage = selected.kind === "region" && region?.transport_cut_message
      ? `<p class="transport-map-message" data-ui="transport-map-source">${esc(region.transport_cut_message)}</p>`
      : "";
    return `<section class="dark-card selection-card"><div class="selection-head"><div class="selection-emblem">${icon(selected.kind === "army" ? "army" : "pin")}</div><div class="selection-copy"><div class="selection-label">${selected.kind === "army" ? "当前军队" : "当前州域"}</div><h3>${esc(selected.title)}</h3><p>${esc(selected.sub)}</p></div></div><div class="detail-grid">${selected.rows.map(([k,v])=>`<div class="detail"><div class="k">${esc(k)}</div><div class="v">${displayNumber(v,1)}</div></div>`).join("")}</div>${transportMessage}</section>`;
  }

  function actionListHtml() {
    const actions = asArray(ui.state.commands?.actions).filter((row)=>row.category===ui.actionCategory);
    return actions.length ? actions.map((action)=>`<button class="action-card ${action.action_id===ui.selectedAction?"active":""}" data-action-id="${esc(action.action_id)}"><strong>${esc(action.label)}</strong><span>${asArray(action.field_requirements).map((f)=>({region:"州域",army:"军队",target:"目标",amount:"投入"}[f]||f)).join(" · ") || "直接执行"}</span></button>`).join("") : '<div class="empty full">当前没有可用行动。</div>';
  }

  function fieldOptions(rows, valueKey, labelKey, selected) {
    return asArray(rows).map((row)=>{
      const value = typeof row === "string" ? row : row[valueKey];
      const label = typeof row === "string" ? row : row[labelKey] || value;
      const blocked = !choiceEnabled(row);
      const blockedLabel = row?.blocked_code === "transport_source_exhausted" ? " · 已裁尽"
        : directControlGuidance(row).delegated ? " · 委任限制直接下令" : " · 当前不可用";
      return `<option value="${esc(value)}" ${value===selected?"selected":""} ${blocked?"disabled":""}>${esc(label)}${blocked?blockedLabel:""}</option>`;
    }).join("");
  }

  function transportSourceStatusLabel(status) {
    if (status === "available") return "尚可裁";
    if (status === "exhausted") return "已裁尽";
    return "状态未明";
  }

  function transportSourceContractHtml(action) {
    if (action?.action_id !== "cut_transport") return "";
    const rows = asArray(action.regions).filter((row) => row?.transport_source);
    if (!rows.length) return "";
    return `<div class="transport-source-contract" data-ui="transport-source-contract"><div class="transport-source-head"><strong>地区驿传节余</strong><span>后端权威状态</span></div><div class="transport-source-list">${rows.map((row) => {
      const source = row.transport_source;
      const status = transportSourceStatusLabel(source.status);
      return `<article class="transport-source-row ${esc(source.status)}" data-ui="transport-source-row" data-region-id="${esc(row.region_id)}"><div><b>${esc(row.label || row.region_id)}</b><span>${esc(status)}</span></div><p>${esc(source.message)}</p><small>剩余 ${displayNumber(source.remaining_uses)} 次 · 固定节余 ${displayNumber(source.remaining_savings)}${source.irreversible === true ? " · 本局不可恢复" : ""}</small></article>`;
    }).join("")}</div></div>`;
  }

  function composerHtml() {
    const action = currentAction();
    if (!action) return '<div class="composer"><div class="empty">先选择一种行动。</div></div>';
    reconcileForm(action);
    const req = new Set(asArray(action.field_requirements));
    const armyRow = actionArmy(action);
    const regionRows = actionRegions(action);
    const regionId = formRegion(regionRows);
    const chosenRegion = regionRows.find((row) => row.region_id === regionId);
    const mapRegion = asArray(ui.state.map?.regions).find((row) => row.id === regionId);
    const missingRegion = {
      region_id: regionId,
      label: mapRegion?.label || regionId || "请选择州域",
      enabled: false,
    };
    const regionOptions = chosenRegion ? regionRows : [missingRegion, ...regionRows];
    const targetRows = asArray(armyRow?.attack_targets);
    const max = amountLimit(action);
    const amount = formAmount(action);
    const amountChoices = amountPresets(action);
    const fields = [];
    if (req.has("army")) fields.push(`<div class="field full"><label>军队</label><select data-form="army">${fieldOptions(action.armies,"army_id","label",ui.formArmy)}</select></div>`);
    if (req.has("region")) fields.push(`<div class="field ${req.has("army")?"full":""}"><label>${req.has("army")?"进军目标":"州域"}</label><select data-form="region">${fieldOptions(regionOptions,"region_id","label",regionId)}</select></div>`);
    if (req.has("target")) fields.push(`<div class="field full"><label>攻击目标</label><select data-form="target">${fieldOptions(targetRows,"army_id","label",ui.formTarget)}</select></div>`);
    if (req.has("amount")) fields.push(`<div class="field full"><label>投入 / 数额（上限 ${displayNumber(max)}）</label><div class="amount-row"><input type="number" min="1" max="${max}" step="1" value="${max > 0 && amount > 0 ? esc(amount) : ""}" data-form="amount" ${max ? "" : "disabled"}><span class="queue-cost">${max ? "后端复核" : "当前无可用额度"}</span></div><div class="amount-options">${amountChoices.map((n)=>`<button class="seg ${amount===n?"active":""}" data-amount="${n}">${n}</button>`).join("")}</div></div>`);
    const payload = actionPayload(action);
    const blockedChoice = req.has("army")
      ? asArray(action.armies).find((row) => row.army_id === ui.formArmy && !choiceEnabled(row))
      : chosenRegion && !choiceEnabled(chosenRegion) ? chosenRegion : null;
    const blockedGuidance = directControlGuidance(blockedChoice);
    const blockedNotice = blockedChoice
      ? `<div class="r2-blocked"><strong>${esc(blockedChoice.label || "当前对象")} · ${esc(blockedGuidance.title)}</strong><p>${esc(blockedGuidance.message)}</p>${blockedChoice.governance_surface === "delegation" ? '<button class="primary" data-ui="delegation">查看军政委任</button>' : ""}</div>`
      : "";
    const effectTitle = action.action_id === "cut_transport" ? "行动作用" : "饷账作用";
    const effectHint = action.effect_hint
      ? `<div class="action-effect-contract" data-ui="action-effect-contract"><strong>${esc(effectTitle)}</strong><span>${esc(action.effect_hint)}</span></div>`
      : "";
    return `<div class="composer"><div class="section-head"><div><div class="section-kicker">EDICT DRAFT</div><div class="section-title">${esc(action.label)}</div></div><span class="badge">${esc(action.category)}</span></div><div class="form-grid">${fields.join("") || '<div class="empty full">这道旨意无需额外参数。</div>'}</div>${effectHint}${transportSourceContractHtml(action)}${blockedNotice}${req.has("region") && !chosenRegion ? '<div class="r2-blocked">所选州域无法执行这道旨意，请另选可用州域。</div>' : ""}<div class="composer-foot"><div class="composer-note">合法性、成本与 canonical command 均由后端决定。</div><button class="primary" data-ui="add-action" ${payload?"":"disabled"}>加入本月旨意</button></div></div>`;
  }

  function commandDeskHtml() {
    const actions = asArray(ui.state.commands?.actions);
    const hasAdmin = actions.some((row)=>row.category==="administrative"), hasMilitary = actions.some((row)=>row.category==="military");
    return `<aside class="right">${selectionHtml()}<section class="dark-card command-card"><div class="section-head"><div><div class="section-kicker">COMMAND DESK</div><div class="section-title">拟旨</div></div><span class="badge">${actions.length}</span></div><div class="command-tabs"><button class="command-tab ${ui.actionCategory==="administrative"?"active":""}" data-category="administrative" ${hasAdmin?"":"disabled"}>内政</button><button class="command-tab ${ui.actionCategory==="military"?"active":""}" data-category="military" ${hasMilitary?"":"disabled"}>军务</button></div><div class="action-list">${actionListHtml()}</div>${composerHtml()}</section></aside>`;
  }

  function queueEffectForecastHtml(item) {
    const forecast = item?.effect_forecast;
    if (!forecast) return "";
    return `<div class="queue-effect-forecast" data-ui="liao-effect-forecast"><b>当前账面预计</b><span>预计国库支出 ${displayNumber(forecast.treasury_spend,1)}</span><span>预计督师欠项减少 ${displayNumber(forecast.central_claim_reduction,1)}</span><span>预计边军积欠减少 ${displayNumber(forecast.frontier_arrears_reduction,1)}</span><span>非中央欠项用途（预计） ${displayNumber(forecast.non_claim_spend,1)}</span><span>预计效率损耗 ${displayNumber(forecast.efficiency_loss,1)}</span><small>两账联动不可相加；非实际回执；前序旨意执行后可能变化</small></div>`;
  }

  function queuePanelHtml() {
    const queue = ui.state.queue || {items:[],blockers:[]};
    const items = asArray(queue.items);
    const blockers = asArray(queue.blockers);
    const canExecute = Boolean(ui.state.capabilities?.execute_month) && !ui.busy;
    const eventKinds = new Set(asArray(ui.state.capabilities?.event_kinds));
    return `<section class="queue-bar"><div class="queue-main"><div class="queue-label"><strong>本月旨意 <b>${items.length}</b></strong><span>统一执行，顺序生效</span></div><div class="queue-items">${items.length?items.map((item,index)=>`<div class="queue-item"><div><div class="queue-command">${index+1}. ${esc(item.canonical_command)}</div><div class="queue-cost">预计 ${displayNumber(item.estimated_cost,1)} · ${esc(item.validation_message)}</div>${queueEffectForecastHtml(item)}</div><div class="queue-tools"><button data-queue-move="${esc(item.queue_id)}" data-index="${index-1}" ${index===0?"disabled":""}>${icon("up")}</button><button data-queue-move="${esc(item.queue_id)}" data-index="${index+1}" ${index===items.length-1?"disabled":""}>${icon("down")}</button><button data-queue-remove="${esc(item.queue_id)}">${icon("trash")}</button></div></div>`).join(""):'<div class="queue-empty">空队列也可执行，表示本月不另下新旨。</div>'}</div></div><div class="queue-actions"><div class="queue-total"><div class="k">预计开销</div><div class="v">${displayNumber(queue.estimated_total_cost,1)}</div></div>${items.length&&eventKinds.has("queue_clear")?'<button class="secondary small" data-ui="clear-queue">清空</button>':""}<button class="primary execute" data-ui="execute" ${canExecute?"":"disabled"}>${blockers.length?esc(blockers[0].message):(items.length?"执行本月":"空过本月")}</button></div></section>`;
  }

  function queueModalHtml() {
    if (!ui.showQueue) return "";
    return `<div class="overlay queue-overlay"><section class="modal queue-modal"><div class="modal-head"><div><div class="eyebrow">MONTHLY EDICTS</div><h2>本月旨意与执行</h2></div><button class="icon-btn close" data-ui="close-queue">${icon("close")}</button></div><div class="modal-body">${queuePanelHtml()}</div></section></div>`;
  }

  function aiSettingsModalHtml() {
    if (!ui.showAI) return "";
    const llm = (ui.runtime || defaultRuntime()).llm || {};
    if (llm.provider === "chatgpt_subscription") {
      return `<div class="overlay ai-overlay"><section class="modal ai-modal"><div class="modal-head"><h2>AI 与模型设置</h2><button class="icon-btn close" data-ui="close-llm-settings">${icon("close")}</button></div><div class="modal-body"><p>ChatGPT 套餐 · ${esc(llm.model)}</p><p>请在游戏侧栏的“ChatGPT 套餐”管理账号和模型。</p><div class="chapter-actions ai-actions"><button type="button" class="secondary" data-ui="llm-clear">恢复离线</button><button type="button" class="primary" data-ui="open-court">进入朝堂</button></div></div></section></div>`;
    }
    const status = llm.connected ? "已连接" : llm.provider === "openai_compatible" ? "尚未连接" : "确定性离线";
    return `<div class="overlay ai-overlay"><section class="modal ai-modal"><div class="modal-head"><div><div class="eyebrow">AI RUNTIME</div><h2>AI 与模型设置</h2></div><button class="icon-btn close" data-ui="close-llm-settings">${icon("close")}</button></div><div class="modal-body"><form id="llm-settings-form"><div class="ai-status-line"><span class="ai-lamp ${llm.connected?"connected":""}"></span><div><strong>${esc(status)}</strong><p>${esc(llm.message || "LLM 配置仅保存在当前 Streamlit 会话，不写入存档。")}</p></div></div><div class="ai-grid"><div class="field"><label>运行模式</label><select name="provider"><option value="deterministic" ${llm.provider!=="openai_compatible"?"selected":""}>确定性离线</option><option value="openai_compatible" ${llm.provider==="openai_compatible"?"selected":""}>OpenAI Compatible</option></select></div><div class="field"><label>模型名</label><input name="model" value="${esc(llm.model || "")}" placeholder="gemma-4-31b"></div><div class="field full"><label>Base URL</label><input name="base_url" value="${esc(llm.base_url || "")}" placeholder="https://.../v1"></div><div class="field"><label>API Key（仅当前会话）</label><input name="api_key" type="password" autocomplete="off" value="" placeholder="可留空"></div><div class="field"><label>Timeout（秒）</label><input name="timeout_s" type="number" min="10" max="600" value="${esc(llm.timeout_s || 180)}"></div><div class="field"><label>后金统帅</label><select name="opponent_mode"><option value="deterministic" ${llm.opponent_mode!=="llm"?"selected":""}>确定性 AI</option><option value="llm" ${llm.opponent_mode==="llm"?"selected":""}>LLM 统帅</option></select></div><div class="field"><label>朝堂奏对</label><select name="advisor_mode"><option value="off" ${llm.advisor_mode!=="llm"?"selected":""}>关闭</option><option value="llm" ${llm.advisor_mode==="llm"?"selected":""}>LLM 官员</option></select></div><div class="field full"><label>战役辅助</label><select name="campaign_assistant"><option value="human" ${llm.campaign_assistant!=="llm_advice"?"selected":""}>玩家亲决</option><option value="llm_advice" ${llm.campaign_assistant==="llm_advice"?"selected":""}>LLM 督师建议（不自动执行）</option></select></div></div><div class="ai-answer court-entry-note"><div class="section-kicker">朝堂入口</div><p>官员奏对、连续追问、多案拟票与朱批入列均在“朝堂”完成。Windows 单机玩家也可在游戏侧栏的“ChatGPT 套餐”登录。</p></div><div class="chapter-actions ai-actions"><button type="button" class="secondary" data-ui="llm-clear">恢复离线</button><button type="button" class="secondary" data-ui="llm-test">测试连接</button><button type="button" class="secondary" data-ui="open-court">进入朝堂</button><button type="submit" class="primary">保存设置</button></div></form></div></section></div>`;
  }

  function currentCourtOffice() {
    return asArray(ui.court?.offices).find((office) => office.office_id === ui.selectedCourtOffice) || null;
  }

  function currentConversation() {
    const office = currentCourtOffice();
    if (!office?.holder) return null;
    const id = `${office.office_id}::${office.holder.character_id}`;
    return asArray(ui.court?.conversations).find((thread) => thread.conversation_id === id) || null;
  }

  function courtValue(value, digits = 0) {
    return value == null ? "未知" : displayNumber(value, digits);
  }

  function competenceBar(label, value) {
    const amount = value == null ? null : clamp(finite(value) * 100, 0, 100);
    return `<div class="court-competence"><div><span>${esc(label)}</span><b>${amount == null ? "未知" : Math.round(amount)}</b></div><div class="court-bar"><span style="width:${amount == null ? 0 : amount}%"></span></div></div>`;
  }

  function channelLabel(channel) {
    return ({direct_experience:"本人亲历",office_dispatch:"官署军报",court_bulletin:"朝廷通报",local_report:"地方奏报"})[channel] || channel || "军报";
  }

  function confidenceLabel(confidence) {
    return ({exact:"确证",reported:"据报",stale:"迟报"})[confidence] || confidence || "未明";
  }

  function officeListHtml() {
    const offices = asArray(ui.court?.offices);
    const pending = asArray(ui.court?.personnel?.pending_orders).map((row) => String(row.canonical_command || "")).join("\n");
    const groups = [["court","京官"],["local","地方官"],["military","武职"]];
    return groups.map(([kind,label]) => `<section class="court-office-group"><div class="court-group-title">${label}</div>${offices.filter((office)=>office.kind===kind).map((office)=>{
      const selected = office.office_id === ui.selectedCourtOffice;
      const holder = office.holder;
      const hasPersonnelOrder = pending.includes(office.office_id);
      return `<button class="court-office ${selected?"active":""} ${office.vacant?"vacant":""}" data-court-office="${esc(office.office_id)}"><span class="court-office-mark">${office.vacant?"缺":office.can_dialogue?"奏":"职"}</span><span class="court-office-copy"><b>${esc(office.office_id)}</b><small>${holder?esc(holder.name):"空缺"}</small></span>${office.can_request_ticket?'<span class="court-ticket-dot">拟</span>':""}${hasPersonnelOrder?'<span class="court-order-dot">令</span>':""}</button>`;
    }).join("")}</section>`).join("");
  }

  function officeDetailHtml() {
    const office = currentCourtOffice();
    if (!office) return '<div class="court-empty">尚无官职资料。</div>';
    if (!office.holder) return `<div class="court-official-card vacant-card"><div class="official-monogram">缺</div><div class="official-copy"><div class="section-kicker">${esc(office.kind_label)} · VACANT</div><h2>${esc(office.office_id)}</h2><p>${esc(office.description || "此席当前无人任事。")}</p><p class="office-description">${asArray(office.region_scope).length ? `辖 ${esc(office.region_scope.join("、"))}` : "中枢官职"}</p></div><div class="official-status"><span>vacant</span></div></div><div class="court-warning">${esc(office.unavailable_reason || "官职空缺，不能奏对。请在人事页选任合资格人物。")}</div>`;
    const h = office.holder, c = h.competence || {};
    return `<div class="court-official-card"><div class="official-monogram">${esc(h.name.slice(0,1))}</div><div class="official-copy"><div class="section-kicker">${esc(office.kind_label)} · ${esc(office.dialogue_mode)}</div><h2>${esc(h.name)}</h2><p><b>${esc(office.office_id)}</b> · ${esc(h.location || "所在地未明")}</p><p class="office-description">${esc(office.description || (asArray(office.region_scope).length ? `辖 ${office.region_scope.join("、")}` : "奉旨任事"))}</p></div><div class="official-status"><span>${esc(h.status)}</span><span>${esc(h.faction)}</span></div></div><div class="court-stat-grid"><div><small>忠诚</small><strong>${courtValue(h.loyalty,1)}</strong></div><div><small>能力</small><strong>${courtValue(h.ability,1)}</strong></div><div><small>辖区</small><strong>${asArray(office.region_scope).length || "—"}</strong></div><div><small>绑定军队</small><strong>${esc(office.army_id || "—")}</strong></div></div><div class="court-competence-grid">${competenceBar("军事",c.military)}${competenceBar("行政",c.administration)}${competenceBar("财政",c.fiscal)}${competenceBar("后勤",c.logistics)}</div>${office.unavailable_reason?`<div class="court-warning">${esc(office.unavailable_reason)}</div>`:""}`;
  }

  function courtTabsHtml() {
    if (!courtV2()) return "";
    const briefingCount = asArray(ui.court?.briefing?.facts).length;
    const pendingCount = asArray(ui.court?.personnel?.pending_orders).length;
    return `<nav class="court-tabs" aria-label="朝堂官职页面"><button class="${ui.courtTab==="dialogue"?"active":""}" data-court-tab="dialogue">奏对</button><button class="${ui.courtTab==="briefing"?"active":""}" data-court-tab="briefing">军报${briefingCount?` <span>${briefingCount}</span>`:""}</button><button class="${ui.courtTab==="personnel"?"active":""}" data-court-tab="personnel">人事${pendingCount?` <span>${pendingCount}</span>`:""}</button></nav>`;
  }

  function conversationHtml() {
    const office = currentCourtOffice();
    const thread = currentConversation();
    const turns = asArray(thread?.turns);
    const connected = Boolean(ui.runtime?.llm?.connected);
    const canAsk = Boolean(office?.can_dialogue && connected);
    return `<section class="court-dialogue"><div class="court-panel-head"><div><div class="section-kicker">IMPERIAL AUDIENCE</div><h3>御前奏对</h3></div>${thread?`<button class="text-btn" data-ui="court-clear-conversation" data-conversation-id="${esc(thread.conversation_id)}">清空本席对话</button>`:""}</div><div class="court-thread">${turns.length?turns.map((turn)=>`<article class="court-turn ${turn.speaker}"><div class="court-turn-head"><b>${esc(turn.display_name)}</b><span>第 ${esc(turn.month)} 月</span></div><p>${esc(turn.text).replaceAll("\n","<br>")}</p></article>`).join(""):`<div class="court-empty"><b>${office?.holder?`可向${esc(office.holder.name)}奏问本月局势。`:"此席无人奏对。"}</b><span>${!connected?"请先在 AI 设置中连接模型。":office?.unavailable_reason || "回答只作参议，不直接执行旨意。"}</span></div>`}</div><form id="court-dialogue-form" class="court-compose"><textarea name="question" maxlength="600" placeholder="例如：我军现在何处，最近战果如何？" ${canAsk?"":"disabled"}></textarea><div><span>${connected?office?.can_dialogue?"奏对会引用该官员可知的军报与亲历，不会改写世界。":"当前官职不可奏对。":"AI 尚未连接。"}</span><button class="primary" type="submit" ${canAsk?"":"disabled"}>召见奏对</button></div></form></section>`;
  }

  function briefingHtml() {
    const briefing = ui.court?.briefing || {};
    const ownArmy = briefing.own_army;
    const facts = asArray(briefing.facts);
    const limitations = asArray(briefing.limitations);
    const army = ownArmy ? `<article class="own-army-card"><div class="own-army-head"><div><div class="section-kicker">BOUND ARMY</div><h3>${esc(ownArmy.name || ownArmy.army_id)}</h3></div><span class="fact-confidence ${esc(ownArmy.confidence)}">${esc(confidenceLabel(ownArmy.confidence))}</span></div><div class="own-army-grid"><div><small>位置</small><strong>${esc(ownArmy.location || "未明")}</strong></div><div><small>状态</small><strong>${esc(ownArmy.status || "未明")}</strong></div><div><small>兵力</small><strong>${courtValue(ownArmy.manpower,1)}</strong></div><div><small>士气</small><strong>${courtValue(ownArmy.morale,1)}</strong></div><div><small>补给</small><strong>${courtValue(ownArmy.supply,1)}</strong></div></div></article>` : "";
    const factRows = facts.length ? facts.map((fact)=>`<article class="briefing-fact ${fact.importance === "major" ? "major" : ""}"><div class="briefing-fact-head"><div><span class="fact-channel ${esc(fact.channel)}">${esc(channelLabel(fact.channel))}</span>${fact.importance === "major" ? '<span class="fact-major">重大</span>' : ""}</div><span class="fact-confidence ${esc(fact.confidence)}">${esc(confidenceLabel(fact.confidence))}</span></div><h4>${esc(fact.title)}</h4><p>${esc(fact.summary)}</p><footer><span>第 ${esc(fact.month)} 月</span>${fact.region_id?`<span>${esc(fact.region_id)}</span>`:""}</footer></article>`).join("") : '<div class="court-empty"><b>本席暂无可投递军报</b><span>未出现某项事实，不等于它没有发生；这里只显示该官职按职责可知的公开事实。</span></div>';
    return `<section class="court-briefing"><div class="court-panel-head"><div><div class="section-kicker">OFFICIAL BRIEFING</div><h3>亲历与军报</h3></div><span class="briefing-count">${facts.length} 条</span></div>${presentation && courtV2()?'<button class="secondary presentation-entry" data-ui="open-memorial">御案阅奏 · 查看本席公开军报</button>':""}${army}<div class="briefing-list">${factRows}</div>${limitations.length?`<details class="briefing-limitations"><summary>知识边界与奏报限制</summary>${limitations.map((item)=>`<p>${esc(item)}</p>`).join("")}</details>`:""}</section>`;
  }

  function candidateScoreText(candidate) {
    const c = candidate.competence || {};
    const score = value => value == null ? "未知" : String(Math.round(clamp(finite(value) * 100, 0, 100)));
    return `军 ${score(c.military)} · 政 ${score(c.administration)} · 财 ${score(c.fiscal)} · 后 ${score(c.logistics)}`;
  }

  function personnelHtml() {
    if (!courtV2()) return '<section class="court-personnel"><div class="court-empty"><b>当前 Court V1 尚无正式人事契约。</b></div></section>';
    const personnel = ui.court?.personnel || {};
    const office = currentCourtOffice();
    const capabilities = personnel.capabilities || {};
    const filter = ui.personnelFilter.trim().toLowerCase();
    const candidates = asArray(personnel.candidates).filter((candidate) => !filter || [candidate.name,candidate.current_office,candidate.location].some((value)=>String(value||"").toLowerCase().includes(filter)));
    const selected = asArray(personnel.candidates).find((candidate)=>candidate.character_id===ui.selectedPersonnelCandidate) || candidates[0] || null;
    const pending = asArray(personnel.pending_orders);
    const pendingHtml = pending.length ? `<div class="personnel-pending"><div class="section-kicker">PENDING PERSONNEL EDICTS</div>${pending.map((row)=>`<div><span>${icon("seal")}</span><b>${esc(row.canonical_command)}</b><small>已入本月旨意，尚未执行</small></div>`).join("")}</div>` : "";
    if (!office) return `<section class="court-personnel"><div class="court-empty">尚未选择官职。</div></section>`;
    const holder = personnel.current_holder || office.holder;
    if (personnel.selected_office_status === "occupied" && holder) {
      return `<section class="court-personnel"><div class="court-panel-head"><div><div class="section-kicker">PERSONNEL</div><h3>${esc(office.office_id)} · 在任处置</h3></div></div>${pendingHtml}<article class="incumbent-action-card"><div class="official-monogram compact">${esc(holder.name.slice(0,1))}</div><div><h3>${esc(holder.name)}</h3><p>${esc(holder.current_office || office.office_id)} · ${esc(holder.location || "所在地未明")}</p><small>罢免与召回只会加入本月旨意，执行月份后才生效。</small></div></article><div class="personnel-action-row"><button class="secondary danger-outline" data-ui="court-queue-dismissal" ${capabilities.can_dismiss?"":"disabled"}>罢免入列</button><button class="secondary" data-ui="court-queue-recall" ${capabilities.can_recall?"":"disabled"}>召回入列</button></div>${asArray(capabilities.blockers).length?`<div class="court-warning">${capabilities.blockers.map(esc).join("；")}</div>`:""}</section>`;
    }
    return `<section class="court-personnel"><div class="court-panel-head"><div><div class="section-kicker">PERSONNEL</div><h3>${esc(office.office_id)} · 选任</h3></div><span>${candidates.length} 人</span></div>${pendingHtml}<label class="personnel-search"><span>筛选人物</span><input data-personnel-filter value="${esc(ui.personnelFilter)}" placeholder="按姓名、现职或所在地"></label><div class="personnel-body"><div class="candidate-list">${candidates.length?candidates.map((candidate)=>`<button class="candidate-card ${candidate.character_id===selected?.character_id?"active":""} ${candidate.eligible?"":"blocked"}" data-personnel-candidate="${esc(candidate.character_id)}"><div><b>${esc(candidate.name)}</b><span>${esc(candidate.current_office || "待任")} · ${esc(candidate.location || "所在地未明")}</span></div><small>${esc(candidateScoreText(candidate))}</small>${candidate.transfer_warning?`<em>${esc(candidate.transfer_warning)}</em>`:""}${asArray(candidate.blockers).length?`<em class="bad">${esc(candidate.blockers.join("；"))}</em>`:""}</button>`).join(""):'<div class="court-empty">没有符合筛选条件的人物。</div>'}</div>${selected?`<article class="candidate-detail"><div class="candidate-detail-head"><div class="official-monogram compact">${esc(selected.name.slice(0,1))}</div><div><div class="section-kicker">APPOINTMENT CANDIDATE</div><h3>${esc(selected.name)}</h3><p>${esc(selected.current_office || "当前无注册官职")} · ${esc(selected.location || "所在地未明")}</p></div></div><div class="court-stat-grid"><div><small>忠诚</small><strong>${courtValue(selected.loyalty,1)}</strong></div><div><small>能力</small><strong>${courtValue(selected.ability,1)}</strong></div><div><small>状态</small><strong>${esc(selected.status)}</strong></div><div><small>资格</small><strong>${selected.eligible?"可任":"受阻"}</strong></div></div><div class="court-competence-grid">${competenceBar("军事",selected.competence?.military)}${competenceBar("行政",selected.competence?.administration)}${competenceBar("财政",selected.competence?.fiscal)}${competenceBar("后勤",selected.competence?.logistics)}</div>${selected.transfer_warning?`<div class="personnel-warning">${esc(selected.transfer_warning)}</div>`:""}${asArray(selected.blockers).length?`<div class="court-warning">${esc(selected.blockers.join("；"))}</div>`:""}<button class="primary personnel-appoint" data-ui="court-queue-appointment" ${selected.eligible&&capabilities.can_appoint?"":"disabled"}>拟任为${esc(office.office_id)}</button><p class="personnel-note">入列后仍需回到主界面执行本月；此刻不会改变在任、军队主将或世界状态。</p></article>`:""}</div></section>`;
  }

  function courtCenterBodyHtml() {
    if (!courtV2()) return conversationHtml();
    if (ui.courtTab === "personnel") return personnelHtml();
    if (ui.courtTab === "briefing") return briefingHtml();
    return conversationHtml();
  }

  function ticketStatusLabel(status) {
    return ({drafted:"待朱批",queued:"已入列",rejected:"已驳回",shelved:"已搁置",stale:"已过期"})[status] || status || "无票拟";
  }

  function ticketHistoryHtml() {
    const history = asArray(ui.court?.ticket_history);
    if (!courtV2() || !history.length) return "";
    return `<details class="ticket-history"><summary>前票记录 · ${history.length}</summary>${history.slice().reverse().map((row)=>`<div class="ticket-history-row"><div><b>${esc(row.title || row.ticket_id)}</b><small>第 ${esc(row.created_month)} 月 · ${esc(ticketStatusLabel(row.status))}</small></div><span>${row.selected_proposal_index == null ? "未采纳" : `方案 ${Number(row.selected_proposal_index)+1}`}</span></div>`).join("")}</details>`;
  }

  function ticketRequestFormHtml({redraft=false,ticket=null}={}) {
    const chief = asArray(ui.court?.offices).find((office)=>office.office_id==="内阁首辅");
    const connected = Boolean(ui.runtime?.llm?.connected);
    const enabled = connected && chief?.can_request_ticket;
    const formId = redraft ? "court-redraft-form" : "court-ticket-form";
    const button = redraft ? (ticket?.status === "queued" ? "另拟一票" : "重新拟票") : "请首辅拟票";
    return `<form id="${formId}" class="ticket-request ${redraft?"redraft":""}" ${ticket?`data-ticket-id="${esc(ticket.ticket_id)}"`:""}><textarea name="question" maxlength="600" placeholder="可选：告诉首辅本次拟票的侧重点；留空则按当前局势拟数案。" ${enabled?"":"disabled"}></textarea><button class="primary" type="submit" ${enabled?"":"disabled"}>${button}</button></form>${!connected?'<div class="court-warning">AI 尚未连接。请先在顶栏设置模型。</div>':chief?.can_request_ticket?"":`<div class="court-warning">${esc(chief?.unavailable_reason || "内阁首辅当前不可拟票。")}</div>`}`;
  }

  function ticketHtml() {
    const ticket = ui.court?.ticket;
    if (!ticket) return `<section class="court-ticket-panel empty-ticket"><div class="court-panel-head"><div><div class="section-kicker">GRAND SECRETARY TICKET</div><h3>内阁票拟</h3></div></div><div class="ticket-blank"><div class="court-seal small">拟</div><h3>本月尚无票拟</h3><p>请在任首辅依据当前受限局势拟具数案。模型只起草候选，所有行动仍由确定性 validator 校验，且必须由玩家朱批。</p></div>${ticketRequestFormHtml()}${ticketHistoryHtml()}</section>`;
    const proposals = asArray(ticket.proposals);
    const selected = proposals.find((proposal)=>proposal.proposal_index===ui.selectedCourtProposal) || proposals[0];
    const terminal = ticket.status !== "drafted";
    const terminalNote = ({queued:"本票已经原子入列，但尚未执行月份。可以另拟一票继续筹划。",rejected:"本票已经驳回。可据当前局势请首辅重新拟票。",shelved:"本票已搁置。可保留记录并另拟一票。",stale:"本票依据的月份或 Player revision 已过期，必须重新拟票。"})[ticket.status] || "";
    const terminalBlock = terminal && courtV2() ? `<div class="terminal-ticket prominent"><strong>${esc(terminalNote)}</strong>${ticketRequestFormHtml({redraft:true,ticket})}</div>` : "";
    return `<section class="court-ticket-panel"><div class="court-panel-head"><div><div class="section-kicker">GRAND SECRETARY TICKET</div><h3>${esc(ticket.title)}</h3></div><span class="ticket-status ${esc(ticket.status)}">${esc(ticketStatusLabel(ticket.status))}</span></div><div class="ticket-summary"><p>${esc(ticket.strategic_summary)}</p><div class="ticket-priorities">${asArray(ticket.priorities).map((item)=>`<span>${esc(item)}</span>`).join("")}</div></div>${terminalBlock}<div class="proposal-tabs">${proposals.map((proposal)=>`<button class="proposal-tab ${proposal.proposal_index===selected?.proposal_index?"active":""} ${proposal.validator_ok?"":"invalid"}" data-court-proposal="${proposal.proposal_index}"><b>方案 ${proposal.proposal_index+1}</b>${proposal.recommended?'<span>首辅推荐</span>':""}<small>${displayNumber(proposal.estimated_total_cost,1)} 银</small></button>`).join("")}</div>${selected?`<article class="proposal-sheet"><div class="proposal-title"><div><div class="section-kicker">${selected.recommended?"RECOMMENDED":"ALTERNATIVE"}</div><h3>${esc(selected.title)}</h3></div><span class="validation-badge ${selected.validator_ok?"ok":"bad"}">${selected.validator_ok?"可朱批":"不可入列"}</span></div><p class="proposal-rationale">${esc(selected.rationale)}</p><div class="proposal-actions">${asArray(selected.actions).map((action,index)=>`<div class="proposal-action"><span>${index+1}</span><div><b>${esc(action.label)}</b><small>${esc(action.canonical_command)}</small></div><strong>${displayNumber(action.estimated_cost,1)}</strong></div>`).join("")}</div><div class="proposal-grid"><div><small>预期收益</small><p>${esc(selected.expected_benefit)}</p></div><div><small>已知风险</small><p>${esc(selected.known_risk)}</p></div></div>${asArray(selected.validator_errors).length?`<div class="validator-list error"><b>硬错误</b>${selected.validator_errors.map((item)=>`<span>${esc(item)}</span>`).join("")}</div>`:""}${asArray(selected.validator_warnings).length?`<div class="validator-list warning"><b>警告</b>${selected.validator_warnings.map((item)=>`<span>${esc(item)}</span>`).join("")}</div>`:""}<div class="ticket-footer"><div><small>本案预计</small><strong>${displayNumber(selected.estimated_total_cost,1)} 银</strong><span>${ticket.status === "queued" && ticket.selected_proposal_index === selected.proposal_index ? "本案已入列，尚未执行" : "入列后仍未执行"}</span></div><div class="ticket-buttons"><button class="secondary" data-ui="court-shelve-ticket" ${terminal?"disabled":""}>搁置</button><button class="secondary danger-outline" data-ui="court-reject-ticket" ${terminal?"disabled":""}>驳回</button><button class="primary seal-button" data-ui="court-queue-proposal" ${!selected.validator_ok||terminal?"disabled":""}>朱批采纳</button></div></div></article>`:""}<div class="ticket-note"><b>首辅批语</b><p>${esc(ticket.approval_note || "—")}</p><b>已知取舍</b><p>${esc(ticket.known_tradeoffs || "—")}</p></div>${ticketHistoryHtml()}</section>`;
  }

  function courtModalHtml() {
    if (!ui.showCourt) return "";
    if (!validCourtState(ui.court)) return `<div class="overlay court-overlay"><section class="modal court-modal"><div class="modal-head"><div><div class="eyebrow">IMPERIAL COURT</div><h2>御前朝堂</h2></div><button class="icon-btn close" data-ui="close-court">${icon("close")}</button></div><div class="court-contract-missing"><h3>Court contract 尚未接入</h3><p>Host 必须传入 PlayerCourtStateV1 或 V2 及相应 EventResult。</p></div></section></div>`;
    const office = currentCourtOffice();
    const pending = asArray(ui.court?.personnel?.pending_orders).length;
    const facts = asArray(ui.court?.briefing?.facts).length;
    return `<div class="overlay court-overlay"><section class="modal court-modal"><div class="court-topbar"><div><div class="eyebrow">IMPERIAL COURT · MONTH ${esc(ui.court.month)}</div><h2>御前朝堂</h2></div><div class="court-top-actions"><span>Court V${courtVersion()} · Player revision ${esc(ui.court.player_revision)}</span>${pending?`<span class="court-top-badge">人事待行 ${pending}</span>`:""}${facts?`<span class="court-top-badge bulletin">军报 ${facts}</span>`:""}<button class="secondary" data-ui="llm-settings">${icon("ai")} 模型设置</button><button class="icon-btn close" data-ui="close-court">${icon("close")}</button></div></div><div class="court-layout"><aside class="court-offices"><div class="court-rail-head"><div><div class="section-kicker">OFFICES</div><h3>百官班列</h3></div><span>${asArray(ui.court.offices).filter((x)=>!x.vacant).length}/18 在任</span></div><div class="court-office-scroll">${officeListHtml()}</div></aside><main class="court-center"><section class="court-detail">${officeDetailHtml()}</section>${courtTabsHtml()}${courtCenterBodyHtml()}</main><aside class="court-ticket-column">${ticketHtml()}</aside></div><footer class="court-footer"><span>${icon("court")} 当前：${esc(office?.office_id || "未选")}${office?.holder?` · ${esc(office.holder.name)}`:" · 空缺"}</span><span>奏对、军报与拟票不直接改写世界；人事与票拟只在玩家明确入列并执行月份后生效。</span></footer>${ui.busy?busyHtml():""}</section></div>`;
  }

  function transportCutReceiptsHtml(month) {
    const receipts = asArray(month?.transport_cuts);
    if (!receipts.length) return "";
    return `<div class="transport-actual-receipts" data-ui="transport-cut-actual-receipt">${receipts.map((row) => `<article class="transport-actual-receipt"><div><strong>${esc(row.region)} · 裁驿已执行</strong><span>入库 +${displayNumber(row.treasury_gain,1)}</span></div><p>民困 +${displayNumber(row.misery_delta,1)} · 骚动 +${displayNumber(row.unrest_delta,1)} · 本月效力 ${displayNumber(row.factor,2)}</p><small>来源 ${esc(transportSourceStatusLabel(row.source_before?.status))} → ${esc(transportSourceStatusLabel(row.source_after?.status))} · 剩余 ${displayNumber(row.source_after?.remaining_uses)} 次 / ${displayNumber(row.source_after?.remaining_savings)} 节余</small></article>`).join("")}</div>`;
  }

  function receiptModalHtml() {
    if (!ui.showReceipt) return "";
    const receipt = ui.state.receipt;
    const month = receipt?.month, campaign = receipt?.campaign;
    const showCampaign = campaign && (!month || campaign.month_after >= month.month_after);
    return `<div class="overlay" data-overlay="receipt"><section class="modal paper"><div class="modal-head"><div><div class="eyebrow">MONTHLY MEMORIAL</div><h2>本月奏报与回执</h2></div><button class="icon-btn close" data-ui="close-receipt">${icon("close")}</button></div><div class="modal-body"><div class="receipt-grid"><div><div class="section-title">实际执行结果</div><div class="receipt-list" data-ui="liao-actual-receipt">${month ? `${transportCutReceiptsHtml(month)}${asArray(month.confirmations).map((x)=>`<div class="receipt-line" data-ui="actual-confirmation"><span>旨</span><p>${esc(x)}</p></div>`).join("")}${asArray(month.fired_events).map((x)=>`<div class="receipt-event"><strong>${esc(x.title)}</strong><p>${esc(x.summary)}</p></div>`).join("")}` : ""}${showCampaign ? `<div class="receipt-line"><span>战</span><p>选择 ${esc(campaign.choice_label || "战役决断")} · ${campaign.resolved ? "已结算" : "进行中"}</p></div>${campaign.battle?`<div class="receipt-event"><strong>${esc(campaign.battle.outcome)}</strong><p>${esc(campaign.battle.summary)}</p></div>`:""}` : ""}${!month && !showCampaign ? '<div class="empty">尚无月结或战役回执。</div>' : ""}</div></div><div><div class="section-title">账面摘要</div><div class="detail-grid">${month?[["执行月份",month.execution_month],["推进至",month.month_after],["旨意净支出",month.spent],["当前库银",ui.state.resources?.treasury],["执行诏令",asArray(month.executed_edicts).length],["送达消息",asArray(month.delivered_messages).length],["触发战役",month.active_campaign?"是":"否"]].map(([k,v])=>`<div class="detail"><div class="k">${k}</div><div class="v">${displayNumber(v,1)}</div></div>`).join(""):'<div class="empty full">选择一项旨意并执行月份后，这里显示实际结果。</div>'}</div>${month ? '<p class="liao-account-note">税收、军饷等常例收支另计。</p>' : ""}</div></div></div></section></div>`;
  }

  function historyModalHtml() {
    if (!ui.showHistory) return "";
    const history = asArray(ui.state.history).slice().reverse();
    return `<div class="overlay" data-overlay="history"><section class="modal paper"><div class="modal-head"><div><div class="eyebrow">IMPERIAL CHRONICLE</div><h2>中枢史册</h2></div><button class="icon-btn close" data-ui="close-history">${icon("close")}</button></div><div class="modal-body"><div class="receipt-list">${history.length?history.map((row)=>`<div class="receipt-event"><strong>${esc(historyTitle(row))}</strong><p>${row.kind==="campaign"?`第 ${esc(row.execution_month)} 月，${row.resolved?"已经结算":"仍在推进"}。`:`第 ${esc(row.execution_month)} 月至 ${esc(row.month_after)} 月，旨意净支出 ${displayNumber(row.spent,1)}。${asArray(row.confirmations).map(esc).join("；")}`}</p></div>`).join(""):'<div class="empty">还没有可载入史册的记录。</div>'}</div></div></section></div>`;
  }

  function newGameModalHtml() {
    if (!ui.showNewGame) return "";
    const profiles = asArray(ui.bootstrap?.profiles), scenarios = asArray(ui.bootstrap?.scenarios);
    return `<div class="overlay" data-overlay="new-game"><section class="modal paper"><div class="modal-head"><div><div class="eyebrow">NEW REIGN</div><h2>新开一局</h2></div><button class="icon-btn close" data-ui="close-new-game">${icon("close")}</button></div><div class="modal-body"><form id="new-game-form"><div class="new-game-grid"><div class="field"><label>规则 Profile</label><select name="profile_id">${profiles.map((p)=>`<option value="${esc(p.id)}" ${p.id===ui.bootstrap.default_profile_id?"selected":""}>${esc(p.label)} · ${esc(p.status)}</option>`).join("")}</select></div><div class="field"><label>开局情境</label><select name="scenario_pack_id">${scenarios.map((p)=>`<option value="${esc(p.id)}" ${p.id===ui.bootstrap.default_scenario_id?"selected":""}>${esc(p.label)}</option>`).join("")}</select></div><div class="field"><label>Seed</label><input name="seed" type="number" value="0"></div><div class="field"><label>信息模式</label><select name="view_mode"><option value="player_truth">充分信息</option><option value="player_fog">轻雾挑战</option></select></div></div><div class="new-game-note">标准入口默认使用 playable core。开发与兼容 profile 仅供明确选择，不在玩家界面暴露单项 feature 开关。</div><div class="chapter-actions"><button type="button" class="secondary" data-ui="close-new-game">取消</button><button type="submit" class="primary paper-primary">建立新局</button></div></form></div></section></div>`;
  }

  function campaignVisualHtml(campaign) {
    const id = campaign.campaign_id;
    if (id === "taiwan_expedition") return seaCampaignVisual(campaign);
    if (id === "jisi_lubian") return landCampaignVisual(campaign);
    if (["mao_wenlong","yuan_xialing"].includes(id)) return courtCampaignVisual(campaign);
    return `<div class="generic-scene"><div class="generic-scroll"><div class="eyebrow">IMPERIAL DECISION</div><h3>${esc(campaign.title)}</h3><p>${esc(campaign.prompt)}</p></div></div>`;
  }

  function landCampaignVisual(campaign) {
    const selected = ui.campaignChoice;
    const routes = {
      human_command:"M785 120 C720 180 650 220 590 265",
      rush_jizhen:"M850 160 C780 190 700 230 610 280 C540 320 505 350 465 390",
      defend_capital:"M610 280 C540 350 500 430 455 520",
      field_zunhua:"M810 185 C730 220 650 270 565 345",
      guangqumen:"M455 520 C520 470 580 430 625 385",
      pursue_retreat:"M465 390 C545 335 650 280 770 220"
    };
    const path = routes[selected] || routes.human_command;
    const nodes = [[850,160,"辽东"],[760,215,"山海关"],[610,280,"蓟镇"],[565,345,"遵化"],[455,520,"京师"],[330,410,"宣大"]];
    return `<div class="land-map"><svg viewBox="0 0 1000 700"><defs><linearGradient id="landPaper" x1="0" x2="1"><stop stop-color="#d9c08f"/><stop offset="1" stop-color="#9f7448"/></linearGradient><filter id="soft"><feDropShadow dx="0" dy="5" stdDeviation="5" flood-opacity=".3"/></filter></defs><rect width="1000" height="700" fill="url(#landPaper)"/><path d="M120 190 C250 130 390 190 520 130 C650 70 760 125 940 60" fill="none" stroke="rgba(72,45,24,.28)" stroke-width="28"/><path d="M90 610 C250 520 340 555 475 470 C620 375 720 420 910 285" fill="none" stroke="rgba(43,96,119,.2)" stroke-width="34"/><path class="war-route" d="${path}" filter="url(#soft)"/><path d="M850 160 C780 190 700 230 610 280 C540 320 500 410 455 520" fill="none" stroke="rgba(68,43,24,.32)" stroke-width="3" stroke-dasharray="8 8"/>${nodes.map(([x,y,l])=>`<g class="war-node"><circle cx="${x}" cy="${y}" r="17"/><text x="${x}" y="${y+35}">${l}</text></g>`).join("")}<text class="war-label" x="70" y="84">己巳北方战区</text><text class="war-label" x="730" y="620">路线高亮仅为视觉说明，实际效果以右侧回执为准</text></svg></div>`;
  }

  function seaCampaignVisual(campaign) {
    const choice = ui.campaignChoice;
    const fleetX = campaign.day >= 2 ? 710 : campaign.day >= 1 ? 500 : 285;
    const assault = choice === "assault";
    return `<div class="sea-map"><svg viewBox="0 0 1000 700"><defs><linearGradient id="seaG" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#244a5c"/><stop offset="1" stop-color="#0e202a"/></linearGradient><filter id="fleetGlow"><feDropShadow dx="0" dy="0" stdDeviation="8" flood-color="#e6c375" flood-opacity=".7"/></filter></defs><rect width="1000" height="700" fill="url(#seaG)"/><path class="sea-land" d="M0 0H355C335 95 365 160 330 235C290 320 330 420 280 520C250 575 225 640 240 700H0Z"/><path class="sea-land" d="M850 215C930 220 985 280 1000 370V700H805C780 615 805 555 785 490C760 405 770 310 850 215Z"/><path class="sea-route" d="M270 390 C410 315 560 315 815 390"/><g class="fleet" transform="translate(${fleetX} 355)" filter="url(#fleetGlow)"><path d="M-42 28h84l-12 20h-58Z"/><path d="M-4 28v-76M-4-46l48 30H-4Z"/><path d="M-4-12l-38 22h38Z"/><circle cx="-26" cy="48" r="3"/><circle cx="26" cy="48" r="3"/></g><g transform="translate(240 400)"><circle class="fortress" r="22"/><text class="sea-label" y="52">福建 · 泉州</text></g><g transform="translate(825 395)"><rect class="fortress" x="-30" y="-24" width="60" height="48" rx="5"/><path d="M-36-24h72M-22-34v20M0-34v20M22-34v20" stroke="#e4cc94" stroke-width="4"/><text class="sea-label" y="66">台湾大员 · 热兰遮</text></g>${assault?'<g transform="translate(740 350)" fill="#d65d4c"><path d="M0 0l18-7-10 17 19 5-22 3 4 20-12-17-14 13 7-20-20-2 20-8-9-18Z"/></g>':""}<text class="sea-label" x="54" y="80">福建—台湾远征海图</text><text class="sea-label" x="650" y="640">船队位置随战役阶段推进</text></svg></div>`;
  }

  function courtCampaignVisual(campaign) {
    const mao = campaign.campaign_id === "mao_wenlong";
    return `<div class="court-scene"><div class="court-table"><div class="court-seal">${mao?"毛":"袁"}</div><div class="eyebrow">IMPERIAL AUDIENCE</div><h3>${esc(mao?"东江帅臣案":"袁督师下狱之议")}</h3><p>${esc(campaign.prompt)}</p><div class="detail-grid"><div class="detail"><div class="k">案由</div><div class="v">${mao?"军令与牵制":"军功与问责"}</div></div><div class="detail"><div class="k">决断性质</div><div class="v">朝议案牍</div></div></div></div></div>`;
  }

  function campaignModalHtml() {
    const campaign = ui.state.campaign;
    if (!campaign) return "";
    const selected = asArray(campaign.options).find((row)=>row.id===ui.campaignChoice) || campaign.options?.[0];
    const courtDecision = ["mao_wenlong", "yuan_xialing"].includes(campaign.campaign_id);
    const phase = campaign.pending_kind === "jisi_tactical_choice" ? "战役指挥"
      : campaign.pending_kind === "command_choice" ? (courtDecision ? "朝议决断" : "出征决策") : "战役推进";
    const dayCount = campaign.day > 0 && campaign.total_days > 0
      ? `<b>第 ${displayNumber(campaign.day)} / ${displayNumber(campaign.total_days)} 日</b>` : "";
    const llm = (ui.runtime || defaultRuntime()).llm || {};
    const canAsk = llm.connected && llm.campaign_assistant === "llm_advice";
    const advice = llm.campaign_advice
      ? `<div class="campaign-advice"><div class="section-kicker">督师参详</div><p>${esc(llm.campaign_advice)}</p></div>`
      : "";
    return `<div class="overlay campaign-modal"><section class="campaign-shell"><div class="campaign-visual">${campaignVisualHtml(campaign)}<div class="campaign-meta"><span>${phase}</span>${dayCount}</div></div><div class="campaign-copy"><div class="campaign-kicker">${campaign.campaign_id==="taiwan_expedition"?"海上远征":campaign.campaign_id==="jisi_lubian"?"北方战役":"御前朝议"}</div><h2>${esc(campaign.title)}</h2><div class="campaign-prompt">${esc(campaign.prompt)}</div>${campaign.campaign_id === "jisi_lubian" && presentation ? '<button class="secondary presentation-entry" data-ui="open-jisi-film">阅读己巳历史背景</button>' : ""}${advice}<div class="options">${asArray(campaign.options).map((option)=>`<button class="option-card ${option.id===ui.campaignChoice?"active":""}" data-campaign-option="${esc(option.id)}"><div class="option-top"><div class="option-title">${esc(option.label)}</div><div class="option-tags">${option.historical?'<span class="option-tag historical">史实线</span>':""}${option.battle?'<span class="option-tag battle">战斗</span>':""}</div></div><div class="option-summary">${esc(option.summary)}</div>${asArray(option.receipt).length?`<div class="option-effects">${asArray(option.receipt).map((r)=>`<span class="effect-pill"><b>${esc(r.subject)}</b>${esc(r.effect)}</span>`).join("")}</div>`:""}</button>`).join("")}</div><div class="campaign-submit"><div><div class="section-kicker">当前选择</div><strong>${esc(selected?.label || "请选择")}</strong></div><div class="campaign-submit-actions">${canAsk?'<button class="secondary" data-ui="llm-campaign-advice">请督师参详</button>':""}<button class="primary paper-primary" data-ui="campaign-submit" ${selected?"":"disabled"}>朱批决断</button></div></div></div></section></div>`;
  }

  function chapterModalHtml() {
    if (!ui.showChapter) return "";
    const chapter = ui.state.chapter || {}, summary = chapter.summary || {}, outcome = ui.state.outcome;
    const failed = chapter.status === "failed" || outcome;
    const risks = [];
    if (summary.treasury === 0) risks.push("库银见底");
    if (summary.central_dushi_budget_claim?.arrears > 0 || summary.frontier_army_operational_arrears > 0) {
      risks.push("仍有欠饷");
    }
    const stats = [
      {label:"到达月份",value:summary.month_reached},
      {label:"国库",value:summary.treasury},
      {label:"辽东压力",value:summary.liao_pressure},
      {label:"中央督师预算欠项",value:summary.central_dushi_budget_claim?.arrears,ui:"chapter-liao-central-dushi-arrears"},
      {label:"边军实际积欠",value:summary.frontier_army_operational_arrears,ui:"chapter-liao-frontier-army-arrears"},
      {label:"明军兵力",value:summary.ming_manpower},
      {label:"后金占地",value:summary.houjin_occupied},
      {label:"流寇峰值",value:summary.rebel_peak},
    ];
    return `<div class="overlay"><section class="chapter-modal paper"><div class="chapter-hero"><div class="eyebrow">${failed?"DYNASTY OUTCOME":"CHAPTER COMPLETE"}</div><h2>${esc(outcome?.outcome?"长局已定":chapter.title || "崇祯初政三年")}</h2><p>${esc(outcome?.reason || summary.major_outcome_label || chapter.subtitle || "")}</p></div><div class="chapter-body"><div class="chapter-score"><div><div class="section-kicker">本章存续结果</div><strong>${esc(summary.major_outcome_label || outcome?.outcome || chapter.status)}</strong><p>${summary.capital_held?"京师仍在大明控制下。":"政权已经南渡或失去京师。"}</p>${risks.length ? `<p>${risks.join("，")}。</p>` : ""}</div><div class="court-seal">${failed?"败":"存"}</div></div><div class="detail-grid">${stats.map((row)=>`<div class="chapter-stat"${row.ui?` data-ui="${row.ui}"`:""}><div class="k">${row.label}</div><div class="v">${displayNumber(row.value,1)}</div></div>`).join("")}</div><div class="liao-account-note">边防、流寇和财政指标反映结章时的局势。两笔欠饷为联动口径，不可相加。</div>${asArray(summary.campaign_titles).length?`<div class="chapter-campaigns"><div class="section-title">本章重大决断</div>${summary.campaign_titles.map((x)=>`<span>${esc(x)}</span>`).join("")}</div>`:""}<div class="chapter-actions"><button class="secondary" data-ui="new-game">新开一局</button>${summary.continue_available&&!outcome?'<button class="primary paper-primary" data-ui="continue-chapter">继续长局</button>':""}</div></div></section></div>`;
  }

  const DELIBERATION_MAX_ARGUMENT = 600;
  const SAFE_POLICY_STATUS = Object.freeze({ locked: "尚未解锁", council: "廷议解锁", bypass: "中旨开行", planned: "尚未正式开放" });
  const SAFE_CENTRAL_PHASE = Object.freeze({ unavailable: "廷议不可用", idle: "待起议", proposed: "议题已呈", lobbying: "中央游说中", convened: "廷议已召开", passed: "国策已解锁", rejected: "廷议已否决", shelved: "本议已搁置", bypassed: "中旨已降" });
  const SAFE_LOCAL_PHASE = Object.freeze({ unavailable: "地方协作不可用", idle: "尚未召见", pending: "地方候询", consulting: "正在商议", endorsed: "助力有效", refused: "地方未予协作" });
  const SAFE_OUTCOMES = Object.freeze({ swayed: "被说动", unmoved: "不为所动", offended: "被冒犯" });
  const SAFE_PAGES = new Set(["desk", "central", "local", "model"]);

  function safePublicText(value, fallback = "状态未明", limit = 160) {
    if (typeof value !== "string") return fallback;
    const clean = value.replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim();
    return clean ? [...clean].slice(0, limit).join("") : fallback;
  }

  function safeInteger(value, fallback = null) {
    return Number.isSafeInteger(value) && value >= 0 ? value : fallback;
  }

  function safeCost(value) {
    return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value.toFixed(1) : "—";
  }

  function knownLabel(map, key, fallback = "状态未明") {
    return typeof key === "string" && Object.prototype.hasOwnProperty.call(map, key) ? map[key] : fallback;
  }

  function capabilitySet() {
    return new Set(asArray(ui.deliberation?.capabilities?.event_kinds).filter((kind) => DELIBERATION_EVENT_KINDS.has(kind)));
  }

  function deliberationPolicies() {
    return asArray(ui.deliberation?.policy_catalog).slice(0, 32).flatMap((row) => {
      if (!row || typeof row !== "object" || !boundedIdentifier(row.policy_id)) return [];
      const authorization = ["locked", "council", "bypass", "planned"].includes(row.authorization_status) ? row.authorization_status : "locked";
      return [{
        policy_id: row.policy_id,
        title: safePublicText(row.title, "未名国策", 80),
        group_label: safePublicText(row.group_label, "高级策略", 80),
        summary: safePublicText(row.summary, "中枢尚未给出国策说明。", 320),
        implementation_status: row.implementation_status === "active" ? "active" : "planned",
        implementation_status_label: safePublicText(row.implementation_status_label, row.implementation_status === "active" ? "正式可用" : "尚未正式开放", 80),
        authorization_status: authorization,
        authorization_status_label: safePublicText(row.authorization_status_label, SAFE_POLICY_STATUS[authorization], 80),
        central_rule_label: safePublicText(row.central_rule_label, "中央规则未明", 160),
        lifecycle_label: safePublicText(row.lifecycle_label, "制度状态以后端为准", 160),
        can_start_central: row.can_start_central === true,
      }];
    });
  }

  function deliberationActions() {
    return asArray(ui.deliberation?.action_catalog).slice(0, 32).flatMap((row) => {
      if (!row || typeof row !== "object" || !boundedIdentifier(row.action_id)
        || !["region_amount", "amount_only"].includes(row.operation_shape)) return [];
      return [{
        ...row,
        action_id: row.action_id,
        operation_shape: row.operation_shape,
        title: safePublicText(row.title, "未名行动", 80),
        group_label: safePublicText(row.group_label, "御案行动", 80),
        implementation_status_label: safePublicText(row.implementation_status_label, "状态未明", 80),
        policy_gate_status_label: safePublicText(row.policy_gate_status_label, "中央门槛未明", 100),
        local_assistance_mode_label: safePublicText(row.local_assistance_mode_label, "地方助力未明", 100),
        modifier_label: safePublicText(row.modifier_label, "无修正", 120),
        quotes: asArray(row.quotes).slice(0, 512),
      }];
    });
  }

  function selectedPolicyRow() {
    const rows = deliberationPolicies();
    return rows.find((row) => row.policy_id === ui.selectedDeliberationPolicy) || rows[0] || null;
  }

  function selectedActionRow() {
    const rows = deliberationActions();
    return rows.find((row) => row.action_id === ui.selectedDeliberationAction) || rows[0] || null;
  }

  function centralState() {
    const raw = ui.deliberation?.central_deliberation;
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  }

  function localState() {
    const raw = ui.deliberation?.local_assistance;
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  }

  function hostQuote(raw, actionId, operationShape) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw) || raw.action_id !== actionId) return null;
    if (raw.operation_shape !== operationShape || !Number.isSafeInteger(raw.amount) || raw.amount <= 0 || raw.amount > 200) return null;
    const common = {
      action_id: actionId,
      operation_shape: operationShape,
      amount: raw.amount,
      legal: raw.legal === true,
      authorized: raw.authorized === true,
      base_cost: typeof raw.base_cost === "number" && Number.isFinite(raw.base_cost) ? raw.base_cost : null,
      effective_cost: typeof raw.effective_cost === "number" && Number.isFinite(raw.effective_cost) ? raw.effective_cost : null,
      can_queue: raw.can_queue === true,
      blocked_message: safePublicText(raw.blocked_message, "", 320),
    };
    if (operationShape === "amount_only") return common;
    if (!boundedIdentifier(raw.region, 40)) return null;
    return {
      ...common,
      region: raw.region,
      region_label: safePublicText(raw.region_label, raw.region, 120),
      assisted_cost: typeof raw.assisted_cost === "number" && Number.isFinite(raw.assisted_cost) ? raw.assisted_cost : null,
      assistance_status: safePublicText(raw.assistance_status, "unavailable", 40),
      assistance_status_label: safePublicText(raw.assistance_status_label, "助力状态未明", 100),
      can_start_local: raw.can_start_local === true,
    };
  }

  function operationQuotes(action = selectedActionRow()) {
    if (!action) return [];
    return action.quotes.map((row) => hostQuote(row, action.action_id, action.operation_shape)).filter(Boolean);
  }

  function currentOperationQuote() {
    const rows = operationQuotes();
    const action = selectedActionRow();
    if (action?.operation_shape === "amount_only") {
      return rows.find((row) => row.amount === ui.selectedOperationAmount) || rows[0] || null;
    }
    return rows.find((row) => row.region === ui.selectedOperationRegion && row.amount === ui.selectedOperationAmount) || rows[0] || null;
  }

  function operationRegions() {
    const seen = new Set();
    return operationQuotes().filter((quote) => !seen.has(quote.region) && seen.add(quote.region));
  }

  function operationAmounts() {
    const action = selectedActionRow();
    return action?.operation_shape === "amount_only"
      ? operationQuotes()
      : operationQuotes().filter((quote) => quote.region === ui.selectedOperationRegion);
  }

  function reconcileOperationSelection() {
    const rows = operationQuotes();
    if (!rows.length) {
      ui.selectedOperationRegion = "";
      ui.selectedOperationAmount = null;
      return;
    }
    const action = selectedActionRow();
    if (action?.operation_shape === "amount_only") {
      ui.selectedOperationRegion = "";
      if (rows.some((row) => row.amount === ui.selectedOperationAmount)) return;
      ui.selectedOperationAmount = rows[0].amount;
      return;
    }
    if (rows.some((row) => row.region === ui.selectedOperationRegion && row.amount === ui.selectedOperationAmount)) return;
    ui.selectedOperationRegion = rows[0].region;
    ui.selectedOperationAmount = rows[0].amount;
  }

  function operationPayloadForQuote(quote) {
    if (!quote) return null;
    if (quote.operation_shape === "amount_only") {
      return { action_id: quote.action_id, operation_shape: "amount_only", amount: quote.amount };
    }
    return { action_id: quote.action_id, operation_shape: "region_amount", region: quote.region, amount: quote.amount };
  }

  function operationEventPayload() {
    return operationPayloadForQuote(currentOperationQuote());
  }

  function queueOperationEventPayload(quote) {
    return operationPayloadForQuote(quote);
  }

  function localHasContext() {
    return ["pending", "consulting", "endorsed", "refused"].includes(localState().phase);
  }

  function localSessionIsActive() {
    return ["pending", "consulting"].includes(localState().phase);
  }

  function selectedQuoteHasLocalAssistance() {
    const quote = currentOperationQuote();
    return Boolean(quote?.operation_shape === "region_amount" && ["pending", "matched"].includes(quote.assistance_status));
  }

  function canReachLocalPage() {
    if (selectedActionRow()?.operation_shape === "amount_only") return true;
    const quote = currentOperationQuote();
    return localHasContext() || Boolean(quote?.can_start_local && capabilitySet().has("deliberation_start_local"));
  }

  function stanceLabel(subject) {
    return safePublicText(subject?.stance_label, "立场未明", 80);
  }

  function stanceClass(subject) {
    const label = stanceLabel(subject);
    return label.includes("支持") ? "support" : label.includes("反对") ? "oppose" : "neutral";
  }

  function talkLedger(subject) {
    const used = safeInteger(subject?.talks_used, 0);
    const remaining = safeInteger(subject?.talks_remaining, 0);
    return `已谈 ${used} · 尚可 ${remaining}`;
  }

  function conversationRows(scope, subject = {}, localSessionBound = true) {
    const threads = ui.deliberation?.conversation_threads;
    if (Array.isArray(threads)) {
      const scoped = threads.filter((row) => row && typeof row === "object" && row.scope === scope);
      if (scope === "central") {
        const thread = scoped.find((row) => row.office_label === subject.office_label && row.holder_name === subject.holder_name)
          || scoped.find((row) => row.policy_id === centralState().policy_id);
        return asArray(thread?.turns).slice(-24);
      }
      if (!localSessionBound) return [];
      const thread = scoped.find((row) => row.action_id === subject.action_id && row.office_label === subject.office_label) || scoped[0];
      return asArray(thread?.turns).slice(-24);
    }
    if (!threads || typeof threads !== "object") return [];
    const raw = threads[scope];
    if (scope === "central") {
      if (Array.isArray(raw)) {
        if (!raw.length) return [];
        if (raw[0]?.speaker) return raw.slice(-24);
        const thread = raw.find((row) => row?.seat_id === subject.seat_id)
          || raw.find((row) => row?.office_label === subject.office_label && row?.holder_name === subject.holder_name);
        return asArray(thread?.turns).slice(-24);
      }
      if (raw && typeof raw === "object") {
        if (Array.isArray(raw.turns)) return raw.turns.slice(-24);
        return asArray(raw[subject.seat_id]).slice(-24);
      }
      return [];
    }
    if (!localSessionBound) return [];
    if (Array.isArray(raw)) return raw[0]?.speaker ? raw.slice(-24) : asArray(raw[0]?.turns).slice(-24);
    return asArray(raw?.turns).slice(-24);
  }

  function conversationTurnHtml(row) {
    if (!row || typeof row !== "object" || !["player", "official"].includes(row.speaker)) return "";
    const text = safePublicText(row.text, "", 600);
    if (!text) return "";
    const speakerLabel = safePublicText(row.speaker_label, row.speaker === "player" ? "御前陈词" : "官员答复", 120);
    const outcomeLabel = safePublicText(row.outcome_label, "", 120);
    const concern = safePublicText(row.concern_label, "", 80);
    const citations = asArray(row.citation_labels).slice(0, 2)
      .map((value) => safePublicText(value, "", 160)).filter(Boolean);
    return `<div class="delib-message ${row.speaker}"><span class="delib-message-meta">${esc(speakerLabel)}</span>${outcomeLabel ? `<div class="delib-judgment-line"><span class="delib-judgment">${esc(outcomeLabel)}</span>${concern ? `<span>所虑 · ${esc(concern)}</span>` : ""}</div>` : ""}<p>${esc(text)}</p>${citations.length ? `<div class="delib-source-labels"><strong>所据</strong>${citations.map((label) => `<span>${esc(label)}</span>`).join("")}</div>` : ""}${row.fallback === true ? '<span class="delib-message-meta">此说尚不足以改变判断</span>' : ""}</div>`;
  }

  function latestJudgmentHtml(scope) {
    const result = ui.deliberationResult;
    const judgment = result?.judgment;
    if (!judgment || typeof judgment !== "object" || judgment.scope !== scope) return "";
    const outcome = Object.prototype.hasOwnProperty.call(SAFE_OUTCOMES, judgment.outcome) ? judgment.outcome : null;
    const reason = safePublicText(judgment.public_reason, "中枢已返回公开判断。", 240);
    return `<div class="delib-latest-judgment ${result.fallback === true ? "fallback" : ""}">${outcome ? `<span class="delib-judgment ${outcome}">${esc(judgment.outcome_label || SAFE_OUTCOMES[outcome])}</span>` : ""}<div><strong>${result.fallback === true ? "此说尚不足以改变判断" : "本次公开判断"}</strong><p>${esc(reason)}</p></div></div>`;
  }

  function centralSeats() {
    return asArray(centralState().seats).slice(0, 16).filter((seat) => seat && typeof seat === "object" && boundedIdentifier(seat.seat_id));
  }

  function selectedCentralSeat() {
    return centralSeats().find((seat) => seat.seat_id === ui.selectedDeliberationSeat) || centralSeats()[0] || null;
  }

  function canTalkToDeliberationSubject(scope) {
    const subject = scope === "local" ? localState() : selectedCentralSeat();
    const kind = scope === "local" ? "deliberation_talk_local" : "deliberation_talk_central";
    return subject?.can_talk === true && capabilitySet().has(kind);
  }

  function subjectHtml(subject, local = false) {
    const office = safePublicText(subject?.office_label, local ? "地方主官" : "中央席位", 80);
    const holder = subject?.present === false ? "当前缺位" : safePublicText(subject?.holder_name, "在任者未明", 80);
    const concerns = asArray(subject?.concerns).slice(0, 8).map((value) => safePublicText(value, "", 80)).filter(Boolean);
    return `<div class="delib-seat-top"><span class="delib-avatar">${esc(office.slice(0, 1))}</span><span class="delib-seat-title"><strong>${esc(office)}</strong><small>${esc(holder)}</small></span></div><div class="delib-stance-row"><span class="delib-stance ${stanceClass(subject)}">${esc(stanceLabel(subject))}</span><span class="delib-talk-count">${esc(talkLedger(subject))}</span></div><div class="delib-concerns">${concerns.length ? concerns.map((item) => `<span>${esc(item)}</span>`).join("") : "<span>公开关切未明</span>"}</div>`;
  }

  function centralSeatCardHtml(seat) {
    const badges = [
      seat.required_for_vote === true ? '<span class="required">必到</span>' : "",
      seat.veto_power === true ? '<span class="veto">否决席</span>' : "",
      seat.veto_triggered === true ? '<span class="triggered">已触发否决</span>' : "",
    ].filter(Boolean).join("");
    return `<button type="button" class="delib-seat-card ${seat.seat_id === ui.selectedDeliberationSeat ? "selected" : ""}" data-deliberation-seat="${esc(seat.seat_id)}">${subjectHtml(seat)}${badges ? `<div class="r3-seat-rules">${badges}</div>` : ""}</button>`;
  }

  function centralProcedureHtml(central) {
    if (!boundedIdentifier(central.procedure_id) || !Number.isSafeInteger(central.procedure_version)) return "";
    const required = central.required_present === true ? "必到席齐备" : "必到席未齐";
    const veto = central.veto_triggered === true ? "否决已触发" : "否决未触发";
    return `<div class="r3-procedure-strip"><span><small>程序</small><strong>${esc(central.procedure_id)} / ${central.procedure_version}</strong></span><span><small>出席 / 法定</small><strong>${safeInteger(central.present_count, 0)} / ${safeInteger(central.quorum_required, 0)}</strong></span><span><small>支持门槛</small><strong>${safeInteger(central.support_required, 0)}</strong></span><span class="${central.required_present === true ? "good" : "warn"}"><small>必到席</small><strong>${required}</strong></span><span class="${central.veto_triggered === true ? "bad" : "good"}"><small>否决</small><strong>${veto}</strong></span></div>`;
  }

  function deliberationWaitingLabel() {
    if (!(ui.busyKind === "deliberation_talk_central" || ui.busyKind === "deliberation_talk_local")) return "中枢正在受理";
    const elapsed = Math.max(0, Date.now() - ui.deliberationBusyStartedAt);
    if (elapsed < 8000) return "正在措辞……";
    if (elapsed < 16000) return "搁笔沉吟";
    if (elapsed < 24000) return "反复斟酌";
    return "殿内暂静";
  }

  function talkHtml(scope, localSubject = null, localSessionBound = true) {
    const local = scope === "local";
    const subject = local ? (localSubject || localState()) : selectedCentralSeat();
    const canTalk = (!local || localSessionBound) && canTalkToDeliberationSubject(scope);
    const argument = local ? ui.deliberationArgumentLocal : ui.deliberationArgumentCentral;
    const length = [...String(argument || "")].length;
    const office = safePublicText(subject?.office_label, local ? "地方主官" : "中央席位", 80);
    const holder = subject?.present === false ? "当前缺位" : safePublicText(subject?.holder_name, "在任者未明", 80);
    const rows = conversationRows(scope, subject, localSessionBound).map(conversationTurnHtml).filter(Boolean);
    const waiting = ui.busy && ui.busyKind === (local ? "deliberation_talk_local" : "deliberation_talk_central");
    return `<section class="delib-chat-card"><header class="delib-chat-head"><div><h4>${local ? "与地方官商议" : "御前私谈"} · ${esc(office)}</h4><p>${esc(holder)}</p></div><div class="delib-chat-status"><i></i>${waiting ? deliberationWaitingLabel() : esc(talkLedger(subject || {}))}</div></header><div class="delib-chat-log" data-deliberation-log>${rows.length ? rows.join("") : `<div class="delib-message system">${local ? "这里只讨论当前旨意的人手、民情与经办条件。" : "这里只讨论政策本身，不带入地区、规模或地方官。"}</div>`}</div>${latestJudgmentHtml(scope)}<form id="${local ? "deliberation-local-talk-form" : "deliberation-central-talk-form"}" class="delib-compose"><textarea maxlength="600" data-deliberation-argument="${scope}" aria-label="${local ? "地方协作说辞" : "中央私谈说辞"}" placeholder="${local ? "谈人手、时限、安民与地方经办……" : "针对本席公开关切陈说理由……"}" ${canTalk && !ui.busy ? "" : "disabled"}>${esc(argument)}</textarea><div class="delib-compose-foot"><span class="delib-char-count ${length > DELIBERATION_MAX_ARGUMENT ? "over" : ""}" data-deliberation-count="${scope}">${length} / ${DELIBERATION_MAX_ARGUMENT} Unicode 字符</span><button type="submit" class="primary" data-deliberation-submit="${scope}" ${canTalk && !ui.busy && length > 0 && length <= DELIBERATION_MAX_ARGUMENT ? "" : "disabled"}>呈上说辞</button></div></form></section>`;
  }

  function voteSummaryHtml() {
    const central = centralState();
    const allVotes = asArray(central.votes).slice(0, 16);
    const visibleVotes = Number.isInteger(ui.voteRevealCount) ? allVotes.slice(0, ui.voteRevealCount) : allVotes;
    const rows = visibleVotes.map((vote) => `<div class="r3-vote-row"><span>${safeInteger(vote.ordinal, 0)}</span><strong>${esc(safePublicText(vote.office_label, "中央席位", 80))}</strong><small>${esc(safePublicText(vote.holder_name, "在任者未明", 80))}</small><b>${esc(safePublicText(vote.vote_label, "票意未明", 80))}</b></div>`).join("");
    const labels = asArray(central.vote_summary_labels).slice(0, 12).map((value) => safePublicText(value, "", 100)).filter(Boolean);
    return `<section class="delib-vote-card"><h4>廷议唱票</h4><p>每席票意与结论均来自中枢 staging/result。</p><div class="r3-vote-list">${rows || '<div class="delib-vote-empty">召开廷议后逐席显示唱票。</div>'}</div>${labels.length && !Number.isInteger(ui.voteRevealCount) ? `<div class="r2-vote-summary">${labels.map((label) => `<span>${esc(label)}</span>`).join("")}</div>` : ""}</section>`;
  }

  function pageHero(kicker, title, summary, seal, tags = "") {
    return `<div class="r2-hero" data-seal="${esc(seal)}"><div><small>${esc(kicker)}</small><h2>${esc(title)}</h2><p>${esc(summary)}</p></div>${tags ? `<div class="r2-hero-tags">${tags}</div>` : ""}</div>`;
  }

  function principlesHtml(items) {
    return `<div class="r2-principles">${items.map(([glyph, title, copy, cls]) => `<div class="r2-principle ${cls}"><span>${esc(glyph)}</span><div><strong>${esc(title)}</strong><small>${esc(copy)}</small></div></div>`).join("")}</div>`;
  }

  function policyStatusClass(status) {
    return status === "council" ? "good" : status === "bypass" ? "bad" : status === "planned" ? "muted" : "warn";
  }

  function policyCardHtml(policy) {
    const canVisit = policy.implementation_status === "active";
    return `<article class="r2-policy-card"><span class="r2-policy-state ${policyStatusClass(policy.authorization_status)}">${esc(policy.authorization_status_label)}</span><div class="r2-policy-seal">${esc(policy.title.slice(0, 1))}</div><div><small>${esc(policy.group_label)}</small><h4>${esc(policy.title)}</h4><p>${esc(policy.summary)}</p><div class="r2-policy-tags"><span>${esc(policy.central_rule_label)}</span><span>${esc(policy.lifecycle_label)}</span></div></div><div class="r2-policy-actions"><button class="delib-ghost" data-ui="deliberation-select-policy" data-policy-id="${esc(policy.policy_id)}" ${canVisit ? "" : "disabled"}>${canVisit ? "前往中央廷议" : esc(policy.implementation_status_label)}</button></div></article>`;
  }

  function actionCardHtml(action) {
    const selected = action.action_id === ui.selectedDeliberationAction;
    const planned = action.implementation_status !== "active";
    const gateTone = action.policy_gate_status === "authorized" || action.policy_gate_status === "not_required" ? "good" : action.policy_gate_status === "planned" ? "muted" : "warn";
    return `<article class="r3-action-card ${selected ? "selected" : ""}"><span class="r2-policy-state ${gateTone}">${esc(action.implementation_status_label)}</span><div class="r2-policy-seal">${esc(action.title.slice(0, 1))}</div><div><small>${esc(action.group_label)}</small><h4>${esc(action.title)}</h4><div class="r2-policy-tags"><span>中央：${esc(action.policy_gate_status_label)}</span><span>地方：${esc(action.local_assistance_mode_label)}</span></div><p>${esc(action.modifier_label)}</p></div><button class="delib-ghost" data-deliberation-action="${esc(action.action_id)}" ${planned ? "disabled" : ""}>${selected ? "当前旨意" : planned ? "尚未正式开放" : "拟定此旨"}</button></article>`;
  }

  function operationSelectorsHtml(quote) {
    const action = selectedActionRow();
    const regions = operationRegions();
    const amounts = operationAmounts();
    if (action?.operation_shape === "amount_only") {
      return `<div class="r2-form-grid amount-only"><label>裁减力度<select data-deliberation-operation="amount" ${quote ? "" : "disabled"}>${amounts.map((row) => `<option value="${row.amount}" ${row.amount === ui.selectedOperationAmount ? "selected" : ""}>${row.amount}</option>`).join("")}</select></label><div class="r3-no-region"><strong>纯数额国策</strong><span>此旨不选择地区。</span></div></div>`;
    }
    return `<div class="r2-form-grid"><label>目标地区<select data-deliberation-operation="region" ${quote ? "" : "disabled"}>${regions.map((row) => `<option value="${esc(row.region)}" ${row.region === ui.selectedOperationRegion ? "selected" : ""}>${esc(row.region_label)}</option>`).join("")}</select></label><label>规模<select data-deliberation-operation="amount" ${quote ? "" : "disabled"}>${amounts.map((row) => `<option value="${row.amount}" ${row.amount === ui.selectedOperationAmount ? "selected" : ""}>${row.amount}</option>`).join("")}</select></label></div>`;
  }

  function costCardsHtml(quote) {
    if (quote?.operation_shape === "amount_only") {
      return `<div class="r2-cost-grid amount-only"><div><span>实施成本</span><strong>${safeCost(quote?.base_cost)}</strong></div><div class="good"><span>本次预计</span><strong>${safeCost(quote?.effective_cost)}</strong></div></div>`;
    }
    return `<div class="r2-cost-grid"><div><span>基本经办</span><strong>${safeCost(quote?.base_cost)}</strong></div><div class="good"><span>助力报价</span><strong>${safeCost(quote?.assisted_cost)}</strong></div><div class="${quote?.assistance_status === "matched" ? "good" : ""}"><span>本次预计</span><strong>${safeCost(quote?.effective_cost)}</strong></div></div>`;
  }

  function operationPanelHtml() {
    const action = selectedActionRow();
    const quote = currentOperationQuote();
    if (!action) return '<section class="r3-operation-panel"><div class="r2-empty">中枢尚未投影行动目录。</div></section>';
    const amountOnly = action.operation_shape === "amount_only";
    const canQueue = quote?.can_queue === true && capabilitySet().has("deliberation_queue_operation");
    const canLocal = !amountOnly && quote?.can_start_local === true && capabilitySet().has("deliberation_start_local");
    const localPending = selectedQuoteHasLocalAssistance() && ["pending", "consulting"].includes(localState().phase);
    const queueLabel = localPending ? "直接按全价执行" : quote?.assistance_status === "matched" ? "按助力报价加入御案" : "加入御案";
    const localAxis = amountOnly
      ? '<article class="local no-local"><small>地方执行助力</small><strong>中央直接施行</strong><p>此国策没有地区、地方官、grant 或实施折扣。</p><button class="delib-ghost" data-ui="deliberation-go-local">查看无地方阶段</button></article>'
      : `<article class="local"><small>地方执行助力</small><strong>${esc(quote?.assistance_status_label || action.local_assistance_mode_label)}</strong><p>${esc(action.modifier_label)}</p>${action.local_assistance_mode === "optional" ? `<button class="primary" data-ui="deliberation-go-local" ${canLocal || selectedQuoteHasLocalAssistance() ? "" : "disabled"}>${selectedQuoteHasLocalAssistance() ? "查看地方协作" : "召见地方官"}</button>` : ""}</article>`;
    return `<section class="r3-operation-panel"><div class="r2-section-head"><div><small>${amountOnly ? "AMOUNT-ONLY ORDER" : "CONCRETE ORDER"}</small><h3>具体旨意 · ${esc(action.title)}</h3><p>选择只是本地呈现状态；所有选项、数字与合法性都来自后端 quote。</p></div><span class="r2-policy-state ${quote?.can_queue ? "good" : "warn"}">${esc(action.policy_gate_status_label)}</span></div>${operationSelectorsHtml(quote)}<div class="r3-axis-status"><article><small>中央合法性</small><strong>${esc(action.policy_gate_status_label)}</strong><p>${esc(quote?.blocked_message || action.implementation_status_label)}</p>${action.required_policy_id ? `<button class="delib-danger" data-ui="deliberation-go-central" data-policy-id="${esc(action.required_policy_id)}">前往中央廷议</button>` : ""}</article>${localAxis}</div>${costCardsHtml(quote)}${quote?.blocked_message ? `<div class="r2-blocked">${esc(quote.blocked_message)}</div>` : ""}<div class="r3-order-actions"><button class="delib-gold" data-ui="deliberation-queue-operation" ${canQueue && !ui.busy ? "" : "disabled"}>${queueLabel}</button>${canLocal ? '<button class="primary" data-ui="deliberation-start-local">寻求地方助力</button>' : ""}</div></section>`;
  }

  function deskPageHtml() {
    const policies = deliberationPolicies();
    const actions = deliberationActions();
    return `<section class="r2-paper r3-desk">${pageHero("AXIS A ⟂ AXIS B", "御案 · 国策与地方助力正交", "中央决定策略是否合法使用；地方官只为一条具体旨意提供执行加成。二者彼此不授权。", "案", '<span>中央轴：策略合法性</span><span>地方轴：本次执行加成</span>')}${principlesHtml([["中", "中央国策授权", "只回答高级策略能不能用，不包含地区、规模或地方官。", "central"],["⊥", "两轴互不授权", "地方已经配合时，国策仍可能锁定。", "operation"],["地", "地方执行助力", "只回答这条具体旨意能否获得执行修正。", "local"]])}<div class="r2-section-head"><div><h3>政策目录</h3><p>policy card 不包含地方字段。</p></div></div><div class="r2-policy-grid">${policies.map(policyCardHtml).join("") || '<div class="r2-empty">中枢尚未投影政策目录。</div>'}</div><div class="r2-section-head"><div><h3>御案行动</h3><p>action card 才组合显示中央门槛与可选地方助力。</p></div></div><div class="r3-action-grid">${actions.map(actionCardHtml).join("") || '<div class="r2-empty">中枢尚未投影行动目录。</div>'}</div>${operationPanelHtml()}</section>`;
  }

  function centralActionsHtml(policy, projectionMatches = true) {
    const central = centralState();
    const buttons = [];
    if (policy?.can_start_central && capabilitySet().has("deliberation_start_policy")) buttons.push(`<button class="delib-gold" data-ui="deliberation-start-policy" data-policy-id="${esc(policy.policy_id)}">发起中央廷议</button>`);
    if (projectionMatches && central.can_convene === true && capabilitySet().has("deliberation_convene_central")) buttons.push('<button class="delib-gold" data-ui="deliberation-convene">召开廷议</button>');
    if (projectionMatches && central.can_resolve === true && capabilitySet().has("deliberation_resolve_vote")) buttons.push('<button class="delib-gold" data-ui="deliberation-resolve">开始唱票</button>');
    if (projectionMatches && central.can_shelve === true && capabilitySet().has("deliberation_shelve_central")) buttons.push('<button class="delib-ghost" data-ui="deliberation-shelve">搁置此议</button>');
    if (projectionMatches && central.can_bypass === true && policy && capabilitySet().has("deliberation_bypass_policy")) buttons.push(`<button class="delib-danger" data-ui="deliberation-open-bypass" data-policy-id="${esc(policy.policy_id)}">中旨开行</button>`);
    return buttons.join("") || '<span class="r2-policy-unavailable">当前没有中枢允许的处置。</span>';
  }

  function centralPageHtml() {
    const central = centralState();
    const policies = deliberationPolicies();
    const projectedPolicy = policies.find((row) => row.policy_id === central.policy_id) || null;
    const selectedPolicy = selectedPolicyRow();
    const sessionActive = ["proposed", "lobbying", "convened"].includes(central.phase);
    const policy = sessionActive ? (projectedPolicy || selectedPolicy) : (selectedPolicy || projectedPolicy);
    const projectionMatches = Boolean(policy && policy.policy_id === central.policy_id);
    const seats = projectionMatches ? centralSeats() : [];
    const phase = safePublicText(central.phase_label, knownLabel(SAFE_CENTRAL_PHASE, central.phase), 100);
    const council = projectionMatches
      ? `${centralProcedureHtml(central)}<div class="r2-section-head"><div><h3>中央席位</h3><p>${esc(safePublicText(central.vote_rule_label, policy?.central_rule_label || "中央规则未明", 180))}</p></div></div><div class="delib-council-grid">${seats.map(centralSeatCardHtml).join("") || '<div class="r2-empty">当前没有可公开的中央席位。</div>'}</div><div class="delib-chamber">${talkHtml("central")}${voteSummaryHtml()}</div>`
      : '<div class="r2-empty r3-policy-awaiting">当前页面选择尚未成为 world truth。发起廷议后，后端会投影该国策的程序与席位。</div>';
    return `<section class="r2-paper r3-central">${pageHero("POLICY AUTHORIZATION", `中央廷议 · ${esc(policy?.title || central.title || "国策")}`, "这里只审议政策本身是否合法开启；具体地区、规模与地方经办不会进入本页。", "议", `<span>${esc(projectionMatches ? phase : "尚未发起")}</span><span>${esc(projectionMatches ? (central.authorization_status_label || policy?.authorization_status_label || "状态未明") : (policy?.authorization_status_label || "状态未明"))}</span>`)}${council}<div class="r2-inline-actions">${centralActionsHtml(policy, projectionMatches)}</div></section>`;
  }

  function localQuote() {
    const local = localState();
    const current = currentOperationQuote();
    const action = deliberationActions().find((row) => row.action_id === local.action_id);
    const recent = operationQuotes(action).find((row) => row.region === local.target_region && row.amount === local.amount) || null;
    if (localSessionIsActive()) return recent || current;
    if (current && (["matched", "pending"].includes(current.assistance_status) || current.can_start_local)) return current;
    return recent || current;
  }

  function localQuoteMatchesSession(quote) {
    const local = localState();
    return Boolean(localHasContext() && quote && quote.action_id === local.action_id && quote.region === local.target_region && quote.amount === local.amount);
  }

  function localActionsHtml(quote, localSessionBound) {
    const local = localState();
    const buttons = [];
    const localPending = quote?.assistance_status === "pending" && ["pending", "consulting"].includes(local.phase);
    const queueLabel = localPending ? "直接按全价执行" : quote?.assistance_status === "matched" ? "按助力报价加入御案" : "加入御案";
    if (quote?.can_start_local && capabilitySet().has("deliberation_start_local")) buttons.push('<button class="primary" data-ui="deliberation-start-local">召见地方官</button>');
    if (localSessionBound && local.can_request === true && capabilitySet().has("deliberation_request_local")) buttons.push('<button class="primary" data-ui="deliberation-request-local">请行</button>');
    if (localSessionBound && local.can_abandon === true && capabilitySet().has("deliberation_abandon_local")) buttons.push('<button class="delib-ghost" data-ui="deliberation-abandon-local">放弃助力</button>');
    if (quote?.can_queue === true && capabilitySet().has("deliberation_queue_operation")) buttons.push(`<button class="delib-gold" data-ui="deliberation-queue-operation">${queueLabel}</button>`);
    return buttons.join("") || '<span class="r2-policy-unavailable">当前没有可提交的地方处置。</span>';
  }

  function localPageHtml() {
    const local = localState();
    const quote = localQuote();
    const localSessionBound = localQuoteMatchesSession(quote);
    const action = deliberationActions().find((row) => row.action_id === quote?.action_id) || selectedActionRow();
    if (action?.operation_shape === "amount_only" || action?.local_assistance_mode === "none") {
      return `<section class="r2-paper r3-local no-local-surface">${pageHero("NO LOCAL SURFACE", `地方协作 · ${esc(action?.title || "中央国策")}`, "此国策由中央直接施行；本页不会发送地方 callback。", "中", '<span>无地区</span><span>无地方官</span>')}<div class="r3-no-local-empty"><div class="r2-policy-seal">中</div><h3>此国策没有地方阶段</h3><p>没有地区、地方官、grant 或实施折扣。请返回御案选择后端提供的裁减力度。</p><button class="delib-gold" data-ui="deliberation-page-desk">返回御案</button></div></section>`;
    }
    const region = safePublicText(quote?.region_label, localSessionBound ? local.target_region_label : "地区未明", 120);
    const amount = quote?.amount ?? (localSessionBound ? safeInteger(local.amount) : null);
    const phase = localSessionBound ? safePublicText(local.phase_label, knownLabel(SAFE_LOCAL_PHASE, local.phase), 100) : safePublicText(quote?.assistance_status_label, "尚未召见", 100);
    const idle = local.phase === "idle";
    const subject = localSessionBound ? local : idle ? { action_id: quote?.action_id || null, office_label: "地方主官", holder_name: "尚未召见", present: true, concerns: [], talks_used: safeInteger(local.talks_used, 0), talks_limit: safeInteger(local.talks_limit, 0), talks_remaining: safeInteger(local.talks_remaining, 0), stance_label: "尚未商议", can_talk: false } : null;
    const seatBinding = subject ? `${safePublicText(subject.office_label, "地方主官", 80)} · ${subject.present === false ? "当前缺位" : safePublicText(subject.holder_name, "在任者未明", 80)}` : "无同一条地方会话";
    const subjectPanel = subject ? `${subjectHtml(subject, true)}${talkHtml("local", subject, localSessionBound)}` : '<div class="r2-empty">当前具体旨意没有可展示的同一条地方会话；报价与可用操作以后端为准。</div>';
    const modifier = localSessionBound ? local.modifier_label : action?.modifier_label;
    return `<section class="r2-paper r3-local">${pageHero("LOCAL IMPLEMENTATION ASSISTANCE", `地方协作 · ${esc(action?.title || "具体旨意")}`, `${region} · 规模${amount ?? "—"}。这里只商议这条 canonical operation 的执行条件。`, "地", `<span>${esc(phase)}</span><span>${esc(modifier || "修正未明")}</span>`)}<div class="r3-local-warning"><strong>地方协作不解锁国策</strong><span>即使地方已经配合，政策合法性仍由独立的中央轴决定。</span></div><div class="r2-local-layout"><section><div class="r3-binding"><span>行动<strong>${esc(action?.title || "未名行动")}</strong></span><span>地区<strong>${esc(region)}</strong></span><span>规模<strong>${amount ?? "—"}</strong></span><span>地方席位<strong>${esc(seatBinding)}</strong></span></div>${subjectPanel}</section><aside class="r2-local-status"><h4>本次助力报价</h4><p>${esc(safePublicText(modifier, "以后端报价为准", 160))}</p><div class="r2-cost-arrow"><strong>${safeCost(quote?.base_cost ?? (localSessionBound ? local.base_cost : null))}</strong><span>→</span><strong>${safeCost(quote?.assisted_cost ?? (localSessionBound ? local.assisted_cost : null))}</strong></div><div class="delib-action-stack">${localActionsHtml(quote, localSessionBound)}</div></aside></div></section>`;
  }

  function modelPageHtml() {
    return `<section class="r2-paper r3-model">${pageHero("R3 SEMANTIC MODEL", "制度图 · 两种行动形状", "此图只解释静态契约，不从前端推导任何实时规则。", "图")}<div class="r3-model-diagram"><div class="r3-model-node emperor">皇帝 / 玩家</div><div class="r3-model-split"><div><small>region_amount</small><div class="r3-model-node">中央授权</div><b>↓</b><div class="r3-model-node strong">地区 + 数额</div><b>↓</b><div class="r3-model-node strong local">可选地方助力</div></div><span class="r3-perp">或</span><div><small>amount_only</small><div class="r3-model-node">中央授权</div><b>↓</b><div class="r3-model-node strong">只选数额</div><b>↓</b><div class="r3-model-node strong local">中央直接施行</div></div></div><b class="r3-model-down">↓</b><div class="r3-model-node wide">ActionSpec + canonical operation → deterministic execution</div></div><table class="r3-model-table"><thead><tr><th>行动形状</th><th>地方阶段</th><th>后端结果</th></tr></thead><tbody><tr><td>region_amount</td><td>可选</td><td>地区与数额精确绑定；助力不解锁国策</td></tr><tr><td>amount_only</td><td>无</td><td>只提交后端 quote 中的数额</td></tr><tr><td>政策锁定</td><td>任何形状</td><td>policy_locked；前端不提交不可用旨意</td></tr></tbody></table></section>`;
  }

  function currentPageHtml() {
    if (ui.deliberationPage === "central") return centralPageHtml();
    if (ui.deliberationPage === "local") return localPageHtml();
    if (ui.deliberationPage === "model") return modelPageHtml();
    return deskPageHtml();
  }

  function pageTabsHtml() {
    const tabs = [["desk", "御案"],["central", "中央廷议"],["local", "地方协作"],["model", "制度图"]];
    return `<nav class="r2-tabs r3-tabs">${tabs.map(([page, label], index) => `<button data-ui="deliberation-page-${page}" class="${ui.deliberationPage === page ? "active" : ""}"><span>${index + 1}</span>${label}${page === "central" && ["lobbying", "convened"].includes(centralState().phase) ? '<i class="r3-live-dot"></i>' : ""}${page === "local" && ["pending", "consulting"].includes(localState().phase) ? '<i class="r3-live-dot local"></i>' : ""}</button>`).join("")}</nav>`;
  }

  function feedbackHtml() {
    if (ui.deliberationPage !== "desk") return "";
    const feedback = ui.deliberation?.feedback;
    const message = feedback && typeof feedback === "object" ? safePublicText(feedback.message, "", 320) : "";
    return message ? `<div class="delib-feedback ${esc(feedback.kind || "notice")}">${esc(message)}</div>` : "";
  }

  function deliberationBusyHtml() {
    if (!ui.busy) return "";
    const talking = ui.busyKind === "deliberation_talk_central" || ui.busyKind === "deliberation_talk_local";
    return `<div class="delib-busy-cover"><div class="busy-box"><img src="assets/crest-ming.svg" alt=""><strong>${deliberationWaitingLabel()}</strong><span>${talking ? "说辞尚未生效；等待后端返回完整权威 State" : "等待后端返回完整权威 State"}</span></div></div>`;
  }

  function deliberationConfirmHtml() {
    if (!ui.confirmBypass || !boundedIdentifier(ui.confirmBypassPolicy)) return "";
    const policy = deliberationPolicies().find((row) => row.policy_id === ui.confirmBypassPolicy);
    return `<div class="delib-confirm-layer" role="alertdialog" aria-modal="true"><section class="delib-confirm-sheet"><div class="delib-seal danger">旨</div><div class="eyebrow">非常处置 · 二次确认</div><h2>确认以中旨开行${esc(policy?.title || "该国策")}？</h2><p>程序代价与授权结果完全以后端 event result 为准。</p><div class="delib-confirm-actions"><button class="delib-ghost" data-ui="deliberation-cancel-bypass">收回成命</button><button class="delib-danger" data-ui="deliberation-confirm-bypass">确认降中旨</button></div></section></div>`;
  }

  function delegationCapabilityHtml() {
    const canUpdate = delegationCapabilitySet().has("delegation_update_capabilities");
    const selected = new Set(ui.delegationCapabilityDraft);
    const rows = delegationChecklist();
    return `<section class="delegation-card delegation-capabilities"><div class="delegation-card-head"><div><small>MANDATE CHECKLIST</small><h3>督师权限</h3></div><span>${selected.size} / ${rows.length}</span></div><div class="delegation-checklist">${rows.map((row) => `<label><input type="checkbox" data-delegation-capability="${esc(row.capability_id)}" ${selected.has(row.capability_id) ? "checked" : ""} ${canUpdate && !ui.busy ? "" : "disabled"}><span>${esc(row.label)}</span><i>${selected.has(row.capability_id) ? "已授权" : "已收回"}</i></label>`).join("")}</div><button class="secondary delegation-wide" data-ui="delegation-update-capabilities" ${canUpdate && !ui.busy ? "" : "disabled"}>颁行权限变更</button></section>`;
  }

  function delegationFormationHtml() {
    const raw = ui.delegation?.assigned_formations;
    const formations = asArray(raw).filter((row) => row && typeof row === "object" && !Array.isArray(row));
    const empty = Array.isArray(raw) && raw.length === 0
      ? "当前公开列表未列出所属军队；不能据此判断其他军队的编属。"
      : "当前军队编属信息无法确认。";
    return `<section class="delegation-card delegation-formations"><div class="delegation-card-head"><div><small>ASSIGNED FORMATIONS</small><h3>所属军队</h3></div><span>当前显示 ${formations.length} 支</span></div><p class="delegation-guidance">以下仅列当前公开的军队编属，驻地变化不等于解除编属。</p><div class="delegation-formation-list">${formations.length ? formations.map((row) => {
      const guidance = directControlGuidance(row);
      const state = {active:"在编", routed:"溃退", destroyed:"已覆没"};
      const status = Object.hasOwn(state, row.status) ? state[row.status] : "军队状态未明";
      const block = guidance.delegated ? guidance.message
        : safePublicText(row.blocked_message, row.direct_control_blocked === false
          ? "未显示此项委任限制；其他行动条件仍需单独满足。" : "当前直接指挥限制无法确认。", 320);
      return `<article><div class="delegation-formation-mark">军</div><div><strong>${esc(safePublicText(row.label, "军队名称未公开", 80))}</strong><p>${esc(safePublicText(row.location_label, "驻地未公开", 80))} · ${esc(status)}</p><small>${esc(block)}</small></div></article>`;
    }).join("") : `<div class="delegation-empty">${esc(empty)}</div>`}</div></section>`;
  }

  function delegationObservationHtml() {
    const summary = ui.delegation?.observation_summary || {};
    const groups = [
      ["own_local", "辖区直报"],
      ["own_formations", "所属军队"],
      ["friendly_formations", "协同友军"],
      ["enemy_last_contacts", "最近敌情"],
    ];
    const cards = groups.map(([key, label]) => {
      const rows = asArray(summary[key]);
      return `<section><div class="delegation-observation-title"><strong>${label}</strong><span>${rows.length}</span></div>${rows.length ? rows.map((row) => `<article><div><b>${esc(row.label)}</b><small>${esc(row.location_label || "位置未明")} · ${esc(row.status_label)}</small><small>${esc(row.source_label || "已提交军情")} · ${Number.isSafeInteger(row.observed_month) ? `第 ${displayNumber(row.observed_month)} 月` : "观察月份未明"}</small></div><div class="delegation-observation-tags"><span>${row.commandable === true ? "可命令" : "仅可观"}</span><span>${esc(row.freshness)}</span><span>${esc(row.confidence)}</span></div></article>`).join("") : '<div class="delegation-empty compact">暂无公开军报。</div>'}</section>`;
    }).join("");
    return `<section class="delegation-card delegation-observations"><div class="delegation-card-head"><div><small>BOUNDED OBSERVATION</small><h3>督师视野</h3></div><span>后端投影</span></div><div class="delegation-observation-grid">${cards}</div></section>`;
  }

  function delegationOrderHtml() {
    const order = ui.delegation?.operational_order || {};
    const guidance = delegationOrderGuidance(order);
    const title = guidance.title !== guidance.label
      ? `<strong>${esc(guidance.title)}</strong>` : "";
    const objective = safePublicText(order.objective_label, "", 240);
    const objectiveHtml = objective && objective !== guidance.detail
      ? `<p>${esc(objective)}</p>` : "";
    const monthTag = (label, value) => Number.isSafeInteger(value)
      ? `<span><small>${label}</small><strong>第 ${displayNumber(value)} 月</strong></span>`
      : "";
    const months = [
      monthTag("签发", order.issued_month),
      monthTag("回防开始", order.return_started_month),
      monthTag("结案", order.closed_month),
    ].join("");
    const target = order.return_target_label
      ? `<div class="delegation-return-target"><small>回防目的地</small><strong>${esc(order.return_target_label)}</strong></div>`
      : order.status === "returning" ? '<p>回防目的地尚未公开。</p>' : "";
    const resolution = order.resolution_code
      ? `<small class="delegation-resolution">解消事由 · ${esc(order.resolution_code)}</small>`
      : "";
    return `<section class="delegation-card delegation-operational-order"><div class="delegation-card-head"><div><small>OPERATIONAL ORDER</small><h3>临时军令</h3></div><span>${esc(guidance.label)}</span></div><div class="delegation-order">${title}${objectiveHtml}${months ? `<div class="delegation-order-months">${months}</div>` : ""}${target}<div class="delegation-order-regions">${asArray(order.allowed_region_labels).map((value) => `<span>${esc(value)}</span>`).join("")}</div><small>${esc(order.expires_when_label || "")}</small>${resolution}<p class="delegation-order-note">${esc(guidance.detail)}</p></div></section>`;
  }

  function delegationReportHtml() {
    const report = ui.delegation?.mandate_report || {};
    const list = (values, empty) => asArray(values).length
      ? `<ul>${asArray(values).map((value) => `<li>${esc(value)}</li>`).join("")}</ul>`
      : `<p class="delegation-empty compact">${empty}</p>`;
    return `<section class="delegation-card delegation-report"><div class="delegation-card-head"><div><small>MANDATE REPORT</small><h3>督师奏报</h3></div><span>${report.status === "ready" ? "已具奏" : "未具奏"}</span></div><blockquote>${esc(report.public_report || "尚无督师奏报。").replaceAll("\n", "<br>")}</blockquote><div class="delegation-report-grid"><div><strong>所请</strong>${list(report.requests, "暂无请求。")}</div><div><strong>所虑</strong>${list(report.risks, "暂无风险呈报。")}</div></div><div class="delegation-report-tags">${asArray(report.own_formation_labels).map((value) => `<span>所属 · ${esc(value)}</span>`).join("")}${asArray(report.friendly_support_labels).map((value) => `<span>协同 · ${esc(value)}</span>`).join("")}${asArray(report.enemy_contact_labels).map((value) => `<span>敌情 · ${esc(value)}</span>`).join("")}</div></section>`;
  }

  function delegationConversationHtml() {
    const conversation = ui.delegation?.conversation || {};
    const canTalk = delegationCapabilitySet().has("delegation_talk_to_holder");
    const doctrineLabels = {
      defend_frontier: "固守边镇",
      relieve_capital: "赴援京师",
      preserve_force: "保全兵力",
      prioritize_supply: "优先粮饷",
      seek_battle: "寻机决战",
      insufficient_evidence: "军情不足",
    };
    const outcomeLabels = {swayed: "已采纳", unmoved: "持议不变", offended: "触怒"};
    const turns = asArray(conversation.turns);
    const length = [...String(ui.delegationArgument || "")].length;
    return `<section class="delegation-card delegation-conversation"><div class="delegation-card-head"><div><small>IMPERIAL AUDIENCE</small><h3>召见督师</h3></div><span>${displayNumber(conversation.talks_remaining)} / ${displayNumber(conversation.talks_limit)} 次可用</span></div><div class="delegation-thread">${turns.length ? turns.map((turn) => `<article class="${turn.speaker === "emperor" ? "player" : "official"}"><div><strong>${esc(turn.speaker_label)}</strong><small>第 ${displayNumber(turn.turn_number)} 轮${turn.fallback ? " · 安全回退" : ""}</small></div><p>${esc(turn.text).replaceAll("\n", "<br>")}</p>${turn.outcome || turn.doctrine_code ? `<footer><span>${esc(outcomeLabels[turn.outcome] || "")}</span><span>${esc(doctrineLabels[turn.doctrine_code] || "")}</span></footer>` : ""}</article>`).join("") : '<div class="delegation-empty">尚未召见督师。说辞只影响公开判断，不直接改写军队。</div>'}</div><form id="delegation-talk-form" class="delib-compose"><textarea data-delegation-argument maxlength="${DELEGATION_MAX_ARGUMENT}" placeholder="向在任督师说明战略取舍……" ${canTalk && !ui.busy ? "" : "disabled"}>${esc(ui.delegationArgument)}</textarea><div class="delib-compose-foot"><span class="delib-char-count" data-delegation-count>${length} / ${DELEGATION_MAX_ARGUMENT} Unicode 字符</span><button class="primary" data-delegation-submit type="submit" ${canTalk && !ui.busy && length > 0 && length <= DELEGATION_MAX_ARGUMENT ? "" : "disabled"}>召见奏对</button></div></form></section>`;
  }

  function delegationConfirmHtml() {
    const pending = ui.delegationConfirmation;
    if (!pending) return "";
    if (!delegationConfirmationCurrent(pending)) {
      ui.delegationConfirmation = null;
      return "";
    }
    const revoke = pending.kind === "delegation_revoke_mandate";
    const title = revoke ? "确认撤销军政委任？" : "确认完成军队交接？";
    const detail = revoke
      ? "撤销后仍须查看军队交接状态；此操作不会自动完成交接或恢复全部直接指挥。"
      : "仅办理当前委任的军队交接；完成后，其他行动仍须符合各自条件。";
    return `<div class="delegation-confirm-layer"><section role="alertdialog" aria-modal="true" aria-labelledby="delegation-confirm-title"><h3 id="delegation-confirm-title">${title}</h3><p>${detail}</p><div><button class="secondary" data-ui="delegation-cancel-management">取消</button><button class="primary" data-ui="delegation-confirm-management" ${ui.busy ? "disabled" : ""}>${revoke ? "确认撤销" : "确认交接"}</button></div></section></div>`;
  }

  function delegationModalHtml() {
    if (!ui.showDelegation || !validDelegationState(ui.delegation)) return "";
    const office = ui.delegation.office || {};
    const mandate = ui.delegation.mandate || {};
    const officeGuidance = delegationOfficeGuidance(office);
    const mandateGuidance = delegationMandateGuidance(mandate);
    const capabilities = delegationCapabilitySet();
    const feedback = ui.delegation.feedback || {};
    const feedbackMessage = safePublicText(feedback.message, "", 320);
    const action = (kind, label, css = "secondary") => `<button class="${css}" data-ui="${kind}" ${capabilities.has(kind.replaceAll("-", "_")) && !ui.busy ? "" : "disabled"}>${label}</button>`;
    return `<div class="overlay delegation-overlay"><section class="delegation-modal r2-shell" data-version="1.11.6"><header class="r2-topbar"><div class="r2-brand"><img src="assets/crest-ming.svg" alt=""><div><small>MING WORLD ENGINE · DELEGATION V2</small><h2>军镇 / 督师</h2><p>查看任职、军政委任、军队编属与临时军令</p></div></div><button class="icon-btn close" data-ui="close-delegation" aria-label="关闭军镇与督师界面">${icon("close")}</button></header>
      <main class="delegation-workspace"><section class="delegation-hero r2-paper"><div class="delegation-seal">督</div><div class="delegation-office-guidance"><small>${esc(safePublicText(office.office_label, "督师官职", 80))} · 任职</small><h2>${esc(officeGuidance.holder)}</h2><p>${esc(officeGuidance.label)}</p><button class="secondary" data-ui="delegation-open-personnel" ${courtV2() && validCourtState(ui.court) ? "" : "disabled"}>查看人事</button></div><div class="delegation-state delegation-mandate-guidance"><strong>${esc(mandateGuidance.label)}</strong>${mandate.status !== "none" && typeof mandate.holder_name === "string" ? `<span>本份委任的受任者：${esc(safePublicText(mandate.holder_name, "姓名未公开", 80))}</span>` : ""}<p>${esc(mandateGuidance.detail)}</p><span class="delegation-control-note">${esc(mandateGuidance.control)}</span></div></section>
      ${feedbackMessage ? `<div class="delegation-feedback ${esc(feedback.kind || "notice")}">${esc(feedbackMessage)}</div>` : ""}<div class="delegation-grid"><div>${delegationCapabilityHtml()}${delegationFormationHtml()}${delegationOrderHtml()}<section class="delegation-card delegation-actions"><div class="delegation-card-head"><div><small>GOVERNANCE</small><h3>委任与交接</h3></div><span>当前可办理事项</span></div><p class="delegation-management-note">${office.status === "vacant" ? "官职当前空缺，请先查看人事；本页不会代为任命或虚构继任者。" : "换帅不会自动转授。撤销委任与完成交接须分别办理。"} 按钮是否可用以当前状态为准；查看人事后可在官职列表选择要查看的职位。</p><div>${action("delegation-issue-mandate", "签发全权经略", "primary")}${action("delegation-issue-operational-order", "签发己巳勤王", "primary")}${action("delegation-transfer-to-current-holder", "换帅后转授")}${action("delegation-revoke-mandate", "撤销委任", "delib-danger")}${action("delegation-complete-handover", "完成交接")}</div></section></div><div>${delegationReportHtml()}${delegationObservationHtml()}${delegationConversationHtml()}<p class="delegation-conversation-note">召见是对督师提出指示并听取判断，不会因说一句话就直接调动军队。查看本页说明无需连接模型。</p></div></div></main>${delegationConfirmHtml()}${ui.busy && String(ui.busyKind).startsWith("delegation_") ? '<div class="delib-busy-cover"><div class="busy-box"><img src="assets/crest-ming.svg" alt=""><strong>军镇正在受理</strong><span>等待返回当前完整状态</span></div></div>' : ""}</section></div>`;
  }

  function deliberationModalHtml() {
    if (!ui.showDeliberation || !validDeliberationState(ui.deliberation)) return "";
    if (!SAFE_PAGES.has(ui.deliberationPage)) ui.deliberationPage = "desk";
    return `<div class="overlay deliberation-overlay"><section class="deliberation-modal r2-shell r3-shell" data-version="1.11.6"><header class="r2-topbar"><div class="r2-brand"><img src="assets/crest-ming.svg" alt=""><div><small>MING WORLD ENGINE · R3</small><h2>大明中枢 · 国策、旨意形状与地方助力</h2><p>中央决定策略能否使用；行动可为地区数额或中央纯数额</p></div></div><button class="icon-btn close" data-ui="close-deliberation" aria-label="关闭国策界面">${icon("close")}</button></header>${pageTabsHtml()}<main class="r3-workspace">${currentPageHtml()}${feedbackHtml()}</main>${deliberationBusyHtml()}${deliberationConfirmHtml()}</section></div>`;
  }
  function busyHtml() {
    const talking = ui.busyKind === "deliberation_talk_central" || ui.busyKind === "deliberation_talk_local";
    return ui.busy ? `<div class="busy-cover"><div class="busy-box"><img src="assets/crest-ming.svg" alt=""><strong>${talking ? deliberationWaitingLabel() : "中枢正在受理"}</strong><span>${talking ? "说辞尚未生效；等待后端返回完整 State" : "等待后端返回完整 State"}</span></div></div>` : "";
  }

  function render() {
    if (!validState(ui.state) || !ui.bootstrap) return;
    root.innerHTML = `<div class="app" data-version="1.11.6">${headerHtml()}<div class="workspace">${leftRailHtml()}${mapHtml()}${commandDeskHtml()}</div>${busyHtml()}</div>${queueModalHtml()}${aiSettingsModalHtml()}${courtModalHtml()}${deliberationModalHtml()}${delegationModalHtml()}${receiptModalHtml()}${historyModalHtml()}${newGameModalHtml()}${campaignModalHtml()}${chapterModalHtml()}`;
    presentation?.sync({courtState: ui.showCourt && courtV2() ? ui.court : null,
      campaignId: ui.state.campaign?.campaign_id || null});
    window.MWEBridge.requestHeight();
  }

  function selectAction(id) {
    if (id !== ui.selectedAction) ui.amount = null;
    ui.selectedAction = id;
    render();
  }

  function selectRegion(id) {
    ui.selectedRegion = id;
    const local = asArray(ui.state.map?.armies).find((a)=>a.location===id&&a.commandable);
    ui.selectedArmy = local?.id || "";
    ui.formRegion = id;
    render();
  }

  function selectArmy(id) {
    const army = asArray(ui.state.map?.armies).find((a)=>a.id===id);
    if (!army) return;
    if (army.enabled === false && army.governance_surface === "delegation") {
      ui.showCourt = false;
      ui.showAI = false;
      ui.showDeliberation = false;
      ui.showDelegation = validDelegationState(ui.delegation);
      toast(`${safePublicText(army.name, "当前军队", 80)}：${directControlGuidance(army).message}`, "notice", 5200);
      return render();
    }
    if (army.commandable) {
      ui.selectedArmy = id;
      ui.formArmy = id;
      ui.selectedRegion = army.location;
      ui.formRegion = "";
    }
    else ui.selectedTarget=id;
    reconcileForm(currentAction() || {});
    render();
  }

  function selectCourtOffice(officeId) {
    ui.selectedCourtOffice = officeId;
    const office = asArray(ui.court?.offices).find((row) => row.office_id === officeId);
    ui.courtTab = courtV2() && office?.vacant ? "personnel" : "dialogue";
    ui.personnelFilter = "";
    render();
    if (courtV2() && ui.court?.personnel?.selected_office_id !== officeId) {
      return sendCourt("court_select_office", {office_id: officeId});
    }
  }

  root.addEventListener("click", (evt) => {
    const target = evt.target.closest("button,[data-region],[data-army]");
    if (!target) return;
    if (target.matches("button:disabled")) return;
    if (target.dataset.region) return selectRegion(target.dataset.region);
    if (target.dataset.army) return selectArmy(target.dataset.army);
    if (target.dataset.mapMode) { ui.mapMode=target.dataset.mapMode; return render(); }
    if (target.dataset.category && !target.disabled) {
      ui.actionCategory = target.dataset.category;
      return selectAction(asArray(ui.state.commands?.actions).find((row) => row.category === ui.actionCategory)?.action_id || "");
    }
    if (target.dataset.actionId) return selectAction(target.dataset.actionId);
    if (target.dataset.amount) { ui.amount=Number(target.dataset.amount); return render(); }
    if (target.dataset.queueRemove) return send("queue_remove",{queue_id:target.dataset.queueRemove});
    if (target.dataset.queueMove) return send("queue_move",{queue_id:target.dataset.queueMove,to_index:Number(target.dataset.index)});
    if (target.dataset.campaignOption) { ui.campaignChoice=target.dataset.campaignOption; return render(); }
    if (target.dataset.courtOffice) return selectCourtOffice(target.dataset.courtOffice);
    if (target.dataset.courtProposal != null) { ui.selectedCourtProposal=Number(target.dataset.courtProposal); return render(); }
    if (target.dataset.courtTab) { ui.courtTab=target.dataset.courtTab; return render(); }
    if (target.dataset.personnelCandidate) { ui.selectedPersonnelCandidate=target.dataset.personnelCandidate; return render(); }
    if (target.dataset.deliberationSeat) {
      const seatId = target.dataset.deliberationSeat;
      if (centralSeats().some((seat) => seat.seat_id === seatId)) ui.selectedDeliberationSeat = seatId;
      return render();
    }
    if (target.dataset.deliberationAction) {
      const actionId = target.dataset.deliberationAction;
      if (!deliberationActions().some((row) => row.action_id === actionId && row.implementation_status === "active")) return;
      ui.selectedDeliberationAction = actionId;
      reconcileOperationSelection();
      return render();
    }
    const action = target.dataset.ui;
    if (!action) return;
    if (action==="open-memorial") { if (ui.showCourt && courtV2()) presentation?.openMemorial(ui.court); return; }
    if (action==="open-jisi-film") { if (ui.state.campaign?.campaign_id === "jisi_lubian") presentation?.openFilm(); return; }
    if (action==="queue") { ui.showQueue=true; return render(); }
    if (action==="close-queue") { ui.showQueue=false; return render(); }
    if (action==="court") { ui.showCourt=true; return render(); }
    if (action==="close-court") { ui.showCourt=false; return render(); }
    if (action==="deliberation") {
      ui.showCourt=false;
      ui.showAI=false;
      ui.showDeliberation=true;
      ui.deliberationPage="desk";
      return render();
    }
    if (action==="close-deliberation") {
      ui.showDeliberation=false;
      ui.confirmBypass=false;
      ui.confirmBypassPolicy="";
      return render();
    }
    if (action==="delegation") {
      if (!validDelegationState(ui.delegation)) return;
      ui.showCourt=false;
      ui.showAI=false;
      ui.showDeliberation=false;
      ui.showDelegation=true;
      return render();
    }
    if (action==="close-delegation") { ui.showDelegation=false; ui.delegationConfirmation=null; return render(); }
    if (action==="delegation-open-personnel") {
      if (!courtV2() || !validCourtState(ui.court)) return;
      ui.showDelegation=false;
      ui.delegationConfirmation=null;
      ui.showAI=false;
      ui.showDeliberation=false;
      ui.showCourt=true;
      ui.courtTab="personnel";
      return render();
    }
    if (action==="delegation-cancel-management") {
      ui.delegationConfirmation=null;
      return render();
    }
    if (action==="delegation-confirm-management") {
      const pending = ui.delegationConfirmation;
      ui.delegationConfirmation=null;
      if (ui.busy || !delegationConfirmationCurrent(pending)) return render();
      return sendDelegation(pending.kind, {confirmed:true});
    }
    if (action==="delegation-issue-mandate") {
      if (delegationCapabilitySet().has("delegation_issue_mandate")) {
        return sendDelegation("delegation_issue_mandate", {template_id:DELEGATION_MANDATE_TEMPLATE_ID});
      }
      return;
    }
    if (action==="delegation-update-capabilities") {
      if (!delegationCapabilitySet().has("delegation_update_capabilities")) return;
      const selected = new Set(ui.delegationCapabilityDraft);
      const enabled_capability_ids = delegationChecklist()
        .filter((row) => selected.has(row.capability_id))
        .map((row) => row.capability_id);
      return sendDelegation("delegation_update_capabilities", {enabled_capability_ids});
    }
    if (action==="delegation-issue-operational-order") {
      if (delegationCapabilitySet().has("delegation_issue_operational_order")) {
        return sendDelegation("delegation_issue_operational_order", {order_id:DELEGATION_OPERATIONAL_ORDER_ID});
      }
      return;
    }
    if (action==="delegation-transfer-to-current-holder") {
      if (delegationCapabilitySet().has("delegation_transfer_to_current_holder")) {
        return sendDelegation("delegation_transfer_to_current_holder", {});
      }
      return;
    }
    if (action==="delegation-revoke-mandate") {
      const pending = {kind:"delegation_revoke_mandate", revision:ui.delegation?.player_revision};
      if (!ui.busy && delegationConfirmationCurrent(pending)) {
        ui.delegationConfirmation=pending;
        return render();
      }
      return;
    }
    if (action==="delegation-complete-handover") {
      const pending = {kind:"delegation_complete_handover", revision:ui.delegation?.player_revision};
      if (!ui.busy && delegationConfirmationCurrent(pending)) {
        ui.delegationConfirmation=pending;
        return render();
      }
      return;
    }
    if (action==="deliberation-page-desk") { ui.deliberationPage="desk"; return render(); }
    if (action==="deliberation-page-central") { ui.deliberationPage="central"; return render(); }
    if (action==="deliberation-page-local") { ui.deliberationPage="local"; return render(); }
    if (action==="deliberation-page-model") { ui.deliberationPage="model"; return render(); }
    if (action==="deliberation-select-policy" || action==="deliberation-go-central") {
      const policyId=target.dataset.policyId;
      if (!boundedIdentifier(policyId) || !deliberationPolicies().some((row)=>row.policy_id===policyId)) return;
      ui.selectedDeliberationPolicy=policyId;
      ui.deliberationPage="central";
      return render();
    }
    if (action==="deliberation-go-local") {
      ui.deliberationPage="local";
      if (selectedQuoteHasLocalAssistance()) return render();
      const payload=operationEventPayload();
      const quote=currentOperationQuote();
      if (!payload || !quote?.can_start_local || !capabilitySet().has("deliberation_start_local")) return render();
      return sendDeliberation("deliberation_start_local", payload);
    }
    if (action==="deliberation-start-policy") {
      const policyId=target.dataset.policyId;
      const policy=deliberationPolicies().find((row)=>row.policy_id===policyId);
      if (!boundedIdentifier(policyId) || !policy?.can_start_central || !capabilitySet().has("deliberation_start_policy")) return;
      ui.selectedDeliberationPolicy=policyId;
      ui.deliberationPage="central";
      return sendDeliberation("deliberation_start_policy", {policy_id:policyId});
    }
    if (action==="deliberation-convene") {
      if (capabilitySet().has("deliberation_convene_central")) return sendDeliberation("deliberation_convene_central", {});
      return;
    }
    if (action==="deliberation-resolve") {
      if (capabilitySet().has("deliberation_resolve_vote")) return sendDeliberation("deliberation_resolve_vote", {});
      return;
    }
    if (action==="deliberation-shelve") {
      if (capabilitySet().has("deliberation_shelve_central")) return sendDeliberation("deliberation_shelve_central", {});
      return;
    }
    if (action==="deliberation-open-bypass") {
      const policyId=target.dataset.policyId;
      const policy=deliberationPolicies().find((row)=>row.policy_id===policyId);
      if (!boundedIdentifier(policyId) || !policy || centralState().can_bypass !== true || !capabilitySet().has("deliberation_bypass_policy")) return;
      ui.selectedDeliberationPolicy=policyId;
      ui.confirmBypass=true;
      ui.confirmBypassPolicy=policyId;
      return render();
    }
    if (action==="deliberation-cancel-bypass") {
      ui.confirmBypass=false;
      ui.confirmBypassPolicy="";
      return render();
    }
    if (action==="deliberation-confirm-bypass") {
      const policyId=ui.confirmBypassPolicy;
      const policy=deliberationPolicies().find((row)=>row.policy_id===policyId);
      if (!boundedIdentifier(policyId) || !policy || centralState().can_bypass !== true || !capabilitySet().has("deliberation_bypass_policy")) return;
      ui.confirmBypass=false;
      ui.confirmBypassPolicy="";
      ui.deliberationPage="central";
      return sendDeliberation("deliberation_bypass_policy", {policy_id:policyId,confirmed:true});
    }
    if (action==="deliberation-start-local") {
      const quote=ui.deliberationPage === "local" ? localQuote() : currentOperationQuote();
      const payload=quote ? {action_id:quote.action_id,operation_shape:"region_amount",region:quote.region,amount:quote.amount} : null;
      if (!payload || !quote?.can_start_local || !capabilitySet().has("deliberation_start_local")) return;
      ui.deliberationPage="local";
      return sendDeliberation("deliberation_start_local", payload);
    }
    if (action==="deliberation-request-local") {
      if (localState().can_request === true && capabilitySet().has("deliberation_request_local")) return sendDeliberation("deliberation_request_local", {});
      return;
    }
    if (action==="deliberation-abandon-local") {
      if (localState().can_abandon === true && capabilitySet().has("deliberation_abandon_local")) return sendDeliberation("deliberation_abandon_local", {});
      return;
    }
    if (action==="deliberation-queue-operation") {
      const quote=ui.deliberationPage === "local" ? localQuote() : currentOperationQuote();
      const payload=queueOperationEventPayload(quote);
      if (!payload || !quote?.can_queue || !capabilitySet().has("deliberation_queue_operation")) return;
      return sendDeliberation("deliberation_queue_operation", payload);
    }
    if (action==="open-court") { ui.showAI=false; ui.showCourt=true; return render(); }
    if (action==="llm-settings") { ui.showCourt=false; ui.showAI=true; return render(); }
    if (action==="close-llm-settings") { ui.showAI=false; return render(); }
    if (action==="llm-test") { const form=document.getElementById("llm-settings-form"); if(form) return sendHost("llm_test_connection", llmFormPayload(form)); }
    if (action==="llm-ask") { ui.showAI=false; ui.showCourt=true; return render(); }
    if (action==="llm-campaign-advice") return sendHost("llm_campaign_advice", {campaign_id:String(ui.state.campaign?.campaign_id || ""), choice_ids:asArray(ui.state.campaign?.options).map((option)=>String(option.id))});
    if (action==="llm-clear") { ui.showAI=false; return sendHost("llm_clear_settings", {}); }
    if (action==="court-clear-conversation") { const id=target.dataset.conversationId; if(id) return sendCourt("court_clear_conversation",{conversation_id:id}); }
    if (action==="court-queue-proposal") { const ticket=ui.court?.ticket; if(ticket) return sendCourt("court_queue_proposal",{ticket_id:ticket.ticket_id,proposal_index:Number(ui.selectedCourtProposal)}); }
    if (action==="court-reject-ticket") { const ticket=ui.court?.ticket; if(ticket) return sendCourt("court_reject_ticket",{ticket_id:ticket.ticket_id}); }
    if (action==="court-shelve-ticket") { const ticket=ui.court?.ticket; if(ticket) return sendCourt("court_shelve_ticket",{ticket_id:ticket.ticket_id}); }
    if (action==="court-queue-appointment") { const office=ui.court?.personnel?.selected_office_id||ui.selectedCourtOffice; if(office&&ui.selectedPersonnelCandidate) return sendCourt("court_queue_appointment",{office_id:office,character_id:ui.selectedPersonnelCandidate}); }
    if (action==="court-queue-dismissal") { const office=ui.court?.personnel?.selected_office_id||ui.selectedCourtOffice; if(office) return sendCourt("court_queue_dismissal",{office_id:office}); }
    if (action==="court-queue-recall") { const holder=ui.court?.personnel?.current_holder||currentCourtOffice()?.holder; if(holder?.character_id) return sendCourt("court_queue_recall",{character_id:holder.character_id}); }
    if (action==="receipt") { ui.showReceipt=true; return render(); }
    if (action==="close-receipt") { ui.showReceipt=false; return render(); }
    if (action==="history") { ui.showHistory=true; return render(); }
    if (action==="close-history") { ui.showHistory=false; return render(); }
    if (action==="new-game") { ui.showNewGame=true; ui.showChapter=false; return render(); }
    if (action==="close-new-game") { ui.showNewGame=false; return render(); }
    if (action==="add-action") { const payload=actionPayload(currentAction()); if(payload) return send("queue_add_action",payload); }
    if (action==="clear-queue") return send("queue_clear",{});
    if (action==="execute") { ui.showQueue=false; return send("execute_month",{}); }
    if (action==="campaign-submit" && ui.campaignChoice) return send("campaign_choice",{choice_id:ui.campaignChoice});
    if (action==="continue-chapter") {
      ui.dismissedChapterId = ui.state.chapter.id;
      ui.showChapter = false;
      return render();
    }
  });

  root.addEventListener("change", (evt) => {
    const delegationCapability = evt.target.dataset.delegationCapability;
    if (delegationCapability !== undefined) {
      if (!delegationCapabilitySet().has("delegation_update_capabilities")) return;
      if (!delegationChecklist().some((row) => row.capability_id === delegationCapability)) return;
      const selected = new Set(ui.delegationCapabilityDraft);
      if (evt.target.checked) selected.add(delegationCapability);
      else selected.delete(delegationCapability);
      ui.delegationCapabilityDraft = delegationChecklist()
        .filter((row) => selected.has(row.capability_id))
        .map((row) => row.capability_id);
      return render();
    }
    const operationField = evt.target.dataset.deliberationOperation;
    if (operationField === "region") {
      const quotes = operationQuotes().filter((quote) => quote.region === evt.target.value);
      if (quotes.length) {
        const selected = quotes.find((quote) => quote.amount === ui.selectedOperationAmount) || quotes[0];
        ui.selectedOperationRegion = selected.region;
        ui.selectedOperationAmount = selected.amount;
      }
      return render();
    }
    if (operationField === "amount") {
      const amount = Number(evt.target.value);
      const amountOnly = selectedActionRow()?.operation_shape === "amount_only";
      const selected = operationQuotes().find((quote) => quote.amount === amount && (amountOnly || quote.region === ui.selectedOperationRegion));
      if (selected) ui.selectedOperationAmount = selected.amount;
      return render();
    }
    const field = evt.target.dataset.form;
    if (!field || field === "amount") return;
    if (field==="region") ui.formRegion=evt.target.value;
    if (field==="army") { ui.formArmy=evt.target.value; reconcileForm(currentAction()||{}); }
    if (field==="target") ui.formTarget=evt.target.value;
    render();
  });
  root.addEventListener("input", (evt) => {
    if (evt.target.dataset.form === "amount") {
      ui.amount = evt.target.valueAsNumber;
      const add = root.querySelector('[data-ui="add-action"]');
      if (add) add.disabled = !actionPayload(currentAction());
      for (const preset of root.querySelectorAll("[data-amount]")) {
        preset.classList.toggle("active", Number(preset.dataset.amount) === ui.amount);
      }
    }
    if (evt.target.dataset.delegationArgument !== undefined) {
      const value = String(evt.target.value || "");
      ui.delegationArgument = value;
      const length = [...value].length;
      const count = root.querySelector("[data-delegation-count]");
      if (count) {
        count.textContent = `${length} / ${DELEGATION_MAX_ARGUMENT} Unicode 字符`;
        count.classList.toggle("over", length > DELEGATION_MAX_ARGUMENT);
      }
      const submit = evt.target.closest("form")?.querySelector("[data-delegation-submit]");
      if (submit) submit.disabled = ui.busy
        || !delegationCapabilitySet().has("delegation_talk_to_holder")
        || !value.trim()
        || length > DELEGATION_MAX_ARGUMENT;
      return;
    }
    if (evt.target.dataset.personnelFilter !== undefined) {
      ui.personnelFilter=evt.target.value;
      render();
      const input=document.querySelector("[data-personnel-filter]");
      if(input){input.focus();input.setSelectionRange(input.value.length,input.value.length);}
      return;
    }
    const scope = evt.target.dataset.deliberationArgument;
    if (scope === "central" || scope === "local") {
      const value = String(evt.target.value || "");
      if (scope === "local") ui.deliberationArgumentLocal = value;
      else ui.deliberationArgumentCentral = value;
      const length = [...value].length;
      const count = root.querySelector(`[data-deliberation-count="${scope}"]`);
      if (count) {
        count.textContent = `${length} / ${DELIBERATION_MAX_ARGUMENT} Unicode 字符`;
        count.classList.toggle("over", length > DELIBERATION_MAX_ARGUMENT);
      }
      const form = evt.target.closest("form");
      const submit = form?.querySelector("[data-deliberation-submit]");
      if (submit) submit.disabled = ui.busy || !canTalkToDeliberationSubject(scope) || !value.trim() || length > DELIBERATION_MAX_ARGUMENT;
    }
  });
  function llmFormPayload(form) {
    const data = new FormData(form);
    return {
      provider: String(data.get("provider") || "deterministic"),
      base_url: String(data.get("base_url") || "").trim(),
      model: String(data.get("model") || "").trim(),
      api_key: String(data.get("api_key") || ""),
      timeout_s: Number(data.get("timeout_s") || 180),
      opponent_mode: String(data.get("opponent_mode") || "deterministic"),
      advisor_mode: String(data.get("advisor_mode") || "off"),
      campaign_assistant: String(data.get("campaign_assistant") || "human"),
    };
  }

  root.addEventListener("submit", (evt) => {
    if (evt.target.id === "delegation-talk-form") {
      evt.preventDefault();
      const rawArgument = String(evt.target.querySelector("[data-delegation-argument]")?.value || "");
      const argument = rawArgument.replace(/[\t\r\n]+/g, " ").trim();
      const length = [...argument].length;
      if (!argument) return toast("说辞不可为空。", "error");
      if (length > DELEGATION_MAX_ARGUMENT) return toast(`说辞不得超过 ${DELEGATION_MAX_ARGUMENT} 个 Unicode 字符。`, "error");
      if (!validArgument(argument)) return toast("说辞含有不可发送的控制字符。", "error");
      if (!delegationCapabilitySet().has("delegation_talk_to_holder")) {
        return toast("后端当前不允许召见督师。", "error");
      }
      return sendDelegation("delegation_talk_to_holder", {argument});
    }
    if (evt.target.id === "deliberation-central-talk-form" || evt.target.id === "deliberation-local-talk-form") {
      evt.preventDefault();
      const scope = evt.target.id === "deliberation-local-talk-form" ? "local" : "central";
      const rawArgument = String(evt.target.querySelector("[data-deliberation-argument]")?.value || "");
      const argument = rawArgument.replace(/[\t\r\n]+/g, " ").trim();
      const length = [...argument].length;
      if (!argument) return toast("说辞不可为空。", "error");
      if (length > DELIBERATION_MAX_ARGUMENT) return toast(`说辞不得超过 ${DELIBERATION_MAX_ARGUMENT} 个 Unicode 字符。`, "error");
      if (!validArgument(argument)) return toast("说辞含有不可发送的控制字符。", "error");
      if (scope === "local") {
        if (!canTalkToDeliberationSubject("local")) return toast("后端当前不允许地方谈话。", "error");
        return sendDeliberation("deliberation_talk_local", {argument});
      }
      if (!ui.selectedDeliberationSeat || !canTalkToDeliberationSubject("central")) return toast("后端当前不允许中央私谈。", "error");
      return sendDeliberation("deliberation_talk_central", {seat_id:ui.selectedDeliberationSeat,argument});
    }
    if (evt.target.id === "court-dialogue-form") {
      evt.preventDefault();
      const question=String(new FormData(evt.target).get("question")||"").trim();
      if(question) return sendCourt("court_ask_official",{office_id:ui.selectedCourtOffice,question});
      return;
    }
    if (evt.target.id === "court-ticket-form") {
      evt.preventDefault();
      const question=String(new FormData(evt.target).get("question")||"").trim();
      return sendCourt("court_request_ticket",question?{question}:{});
    }
    if (evt.target.id === "court-redraft-form") {
      evt.preventDefault();
      const question=String(new FormData(evt.target).get("question")||"").trim();
      const ticketId=String(evt.target.dataset.ticketId||ui.court?.ticket?.ticket_id||"");
      if(!ticketId) return;
      const payload={ticket_id:ticketId};
      if(question) payload.question=question;
      return sendCourt("court_redraft_ticket",payload);
    }
    if (evt.target.id === "llm-settings-form") {
      evt.preventDefault();
      ui.showAI=false;
      return sendHost("llm_save_settings", llmFormPayload(evt.target));
    }
    if (evt.target.id !== "new-game-form") return;
    evt.preventDefault();
    const form = new FormData(evt.target);
    ui.showNewGame=false;
    send("new_game",{profile_id:String(form.get("profile_id")),scenario_pack_id:String(form.get("scenario_pack_id")),seed:Number(form.get("seed")||0),chapter_id:"chongzhen_first_36m_v0",view_mode:String(form.get("view_mode")||"player_truth")});
  });

  window.MWEBridge.onRender(({bootstrap,state,event_result,runtime_state,runtime_result,court_state,court_result,deliberation_state,deliberation_result,delegation_state,delegation_result}) => {
    if (!bootstrap || !validState(state)) return;
    ui.bootstrap=deep(bootstrap);
    ui.state=deep(event_result?.state || state);
    ui.eventResult=event_result ? deep(event_result) : null;
    ui.runtime=runtime_state ? deep(runtime_state) : (ui.runtime || defaultRuntime());
    ui.runtimeResult=runtime_result ? deep(runtime_result) : null;
    ui.court=validCourtState(court_result?.state) ? deep(court_result.state) : validCourtState(court_state) ? deep(court_state) : ui.court;
    ui.courtResult=court_result ? deep(court_result) : null;
    const safeDeliberationResult=validDeliberationResult(deliberation_result) ? deliberation_result : null;
    ui.deliberation=validDeliberationState(safeDeliberationResult?.state) ? deep(safeDeliberationResult.state) : validDeliberationState(deliberation_state) ? deep(deliberation_state) : ui.deliberation;
    ui.deliberationResult=safeDeliberationResult ? deep(safeDeliberationResult) : null;
    const safeDelegationResult=validDelegationResult(delegation_result) ? delegation_result : null;
    ui.delegation=validDelegationState(safeDelegationResult?.state) ? deep(safeDelegationResult.state) : validDelegationState(delegation_state) ? deep(delegation_state) : ui.delegation;
    ui.delegationResult=safeDelegationResult ? deep(safeDelegationResult) : null;
    ui.busy=false;
    handleEventResult(event_result);
    handleRuntimeResult(runtime_result);
    handleCourtResult(court_result);
    handleDeliberationResult(safeDeliberationResult);
    handleDelegationResult(safeDelegationResult);
    reconcileState();
    render();
  });
})();
