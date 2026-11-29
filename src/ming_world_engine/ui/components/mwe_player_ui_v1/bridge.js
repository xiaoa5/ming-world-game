(() => {
  "use strict";

  const API_VERSION = 1;
  const PACKAGE_VERSION = "1.11.6";
  const listeners = new Set();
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
  const DELEGATION_EVENT_KINDS = new Set([
    "delegation_issue_mandate",
    "delegation_update_capabilities",
    "delegation_issue_operational_order",
    "delegation_talk_to_holder",
    "delegation_transfer_to_current_holder",
    "delegation_revoke_mandate",
    "delegation_complete_handover",
  ]);
  let hostMode = "none";
  let current = {
    bootstrap: null,
    state: null,
    event_result: null,
    runtime_state: null,
    runtime_result: null,
    court_state: null,
    court_result: null,
    deliberation_state: null,
    deliberation_result: null,
    delegation_state: null,
    delegation_result: null,
  };

  const parseMaybeJson = (value) => {
    if (value == null || value === "") return null;
    if (typeof value !== "string") return value;
    try { return JSON.parse(value); } catch (_error) { return null; }
  };

  const exactObject = (value, keys) => {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    const actual = Object.keys(value).sort();
    const expected = [...keys].sort();
    return actual.length === expected.length && actual.every((key, index) => key === expected[index]);
  };

  const boundedIdentifier = (value, max = 160) => typeof value === "string"
    && value.length > 0
    && value.length <= max
    && value.trim() === value
    && ![...value].some((char) => {
      const point = char.codePointAt(0);
      return point < 32 || point === 127;
    });

  const validArgument = (value) => {
    if (typeof value !== "string" || value.length === 0 || value !== value.trim() || [...value].length > 600) return false;
    return ![...value].some((char) => {
      const point = char.codePointAt(0);
      return point < 32 || point === 127;
    });
  };

  const validRegionAmountPayload = (payload) => exactObject(
    payload,
    ["action_id", "operation_shape", "region", "amount"],
  )
    && boundedIdentifier(payload.action_id)
    && payload.operation_shape === "region_amount"
    && boundedIdentifier(payload.region, 40)
    && Number.isSafeInteger(payload.amount)
    && payload.amount > 0
    && payload.amount <= 200;

  const validAmountOnlyPayload = (payload) => exactObject(
    payload,
    ["action_id", "operation_shape", "amount"],
  )
    && boundedIdentifier(payload.action_id)
    && payload.operation_shape === "amount_only"
    && Number.isSafeInteger(payload.amount)
    && payload.amount > 0
    && payload.amount <= 200;

  const validDeliberationPayload = (kind, payload) => {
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
    return kind === "deliberation_queue_operation"
      && (validRegionAmountPayload(payload) || validAmountOnlyPayload(payload));
  };

  const validDelegationPayload = (kind, payload) => {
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
  };

  const validSchema = (schema, name, versions) => exactObject(schema, ["name", "version"])
    && schema.name === name
    && versions.includes(schema.version);

  const validOutboundEvent = (event) => {
    if (!event || typeof event !== "object" || Array.isArray(event)) return false;
    if (!boundedIdentifier(event.event, 96) || !boundedIdentifier(event.nonce, 128)) return false;
    if (!event.payload || typeof event.payload !== "object" || Array.isArray(event.payload)) return false;
    const name = event.schema?.name;
    if (name === "mwe.player_event") {
      return exactObject(event, ["schema", "event", "nonce", "expected_revision", "payload"])
        && validSchema(event.schema, name, [1])
        && Number.isSafeInteger(event.expected_revision)
        && event.expected_revision >= 0;
    }
    if (name === "mwe.player_host_event") {
      return exactObject(event, ["schema", "event", "nonce", "payload"])
        && validSchema(event.schema, name, [1]);
    }
    if (name === "mwe.player_court_event") {
      return exactObject(event, ["schema", "event", "nonce", "expected_player_revision", "payload"])
        && validSchema(event.schema, name, [1, 2])
        && Number.isSafeInteger(event.expected_player_revision)
        && event.expected_player_revision >= 0;
    }
    if (name === "mwe.player_deliberation_event") {
      return exactObject(event, ["schema", "event", "nonce", "expected_player_revision", "payload"])
        && validSchema(event.schema, name, [3])
        && Number.isSafeInteger(event.expected_player_revision)
        && event.expected_player_revision >= 0
        && validDeliberationPayload(event.event, event.payload);
    }
    if (name === "mwe.player_delegation_event") {
      return exactObject(event, ["schema", "event", "nonce", "expected_player_revision", "payload"])
        && validSchema(event.schema, name, [2])
        && Number.isSafeInteger(event.expected_player_revision)
        && event.expected_player_revision >= 0
        && validDelegationPayload(event.event, event.payload);
    }
    return false;
  };

  const readHostEnvelope = (args = {}) => ({
    bootstrap: parseMaybeJson(args.bootstrap),
    state: parseMaybeJson(args.state),
    event_result: parseMaybeJson(args.event_result),
    runtime_state: parseMaybeJson(args.runtime_state),
    runtime_result: parseMaybeJson(args.runtime_result),
    court_state: parseMaybeJson(args.court_state),
    court_result: parseMaybeJson(args.court_result),
    deliberation_state: parseMaybeJson(args.deliberation_state),
    deliberation_result: parseMaybeJson(args.deliberation_result),
    delegation_state: parseMaybeJson(args.delegation_state),
    delegation_result: parseMaybeJson(args.delegation_result),
  });

  const postStreamlit = (type, payload = {}) => {
    window.parent.postMessage({ isStreamlitMessage: true, type, ...payload }, "*");
  };

  const requestHeight = () => {
    const height = Math.max(
      document.documentElement.scrollHeight,
      document.body?.scrollHeight || 0,
      document.documentElement.getBoundingClientRect().height,
    );
    if (hostMode === "streamlit") {
      postStreamlit("streamlit:setFrameHeight", { height: Math.ceil(height) });
    }
  };

  const notify = () => {
    listeners.forEach((listener) => {
      try { listener(current); } catch (_error) { /* host will render the next state */ }
    });
    requestHeight();
  };

  window.addEventListener("message", (message) => {
    if (message.source !== window.parent) return;
    const data = message.data || {};
    if (data.type === "streamlit:render") {
      hostMode = "streamlit";
      current = readHostEnvelope(data.args || {});
      notify();
      return;
    }
    if (data.type === "mwe:render") {
      hostMode = "embedded";
      current = readHostEnvelope(data);
      notify();
    }
  });

  window.MWEBridge = Object.freeze({
    onRender(listener) {
      if (typeof listener !== "function") return () => {};
      listeners.add(listener);
      if (current.state) listener(current);
      return () => listeners.delete(listener);
    },
    sendEvent(event) {
      if (!validOutboundEvent(event)) {
        return Promise.reject(new TypeError("invalid outbound event"));
      }
      if (hostMode === "streamlit") {
        postStreamlit("streamlit:setComponentValue", { value: event });
        return Promise.resolve(null);
      }
      if (hostMode === "embedded") {
        window.parent.postMessage({ type: "mwe:event", event }, "*");
        return Promise.resolve(null);
      }
      return Promise.reject(new Error("host is not connected"));
    },
    getCurrent() { return current; },
    getHostMode() { return hostMode; },
    requestHeight,
    packageVersion: PACKAGE_VERSION,
  });

  window.addEventListener("DOMContentLoaded", () => {
    postStreamlit("streamlit:componentReady", { apiVersion: API_VERSION });
    const observer = new ResizeObserver(requestHeight);
    observer.observe(document.documentElement);
    requestHeight();
  });
})();
