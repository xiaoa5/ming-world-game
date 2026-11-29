/* Public-state presentation owner. No game events, storage, inference or retries. */
(() => {
  "use strict";

  const ASSET_ROOT = "assets/presentation/";
  // Exact registration values from the separately copied map-registration.json.
  // Court V2 supplies regions, not city coordinates: placesByRegion stays empty.
  const MAP = Object.freeze({
    bounds: { lonMin: 115.5, lonMax: 124.2, latMin: 39.2, latMax: 43 },
    rect: { bottom: 760, left: 246.23787943086552, right: 1353.7621205691344, top: 120 },
    size: { width: 1600, height: 900 },
  });
  const NOTICE = "本局公开朝报，只展示当前官职可知的事实。记载月份不等于发出或送达时间；没有公开坐标时不标注城池落点。";
  const COPERNICUS_CREDIT = "produced using Copernicus WorldDEM™-90 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.";
  const COPERNICUS_DISCLAIMER = "The organisations in charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus WorldDEM™-90.";
  const FACT_CONFIDENCE_LABELS = Object.freeze({ exact: "本条确知", reported: "据报，未独立核实", stale: "旧闻，不能代表当前" });
  // The frozen scene returns its host with an open shadow root, not a style API.
  // This local presentation layer is attached once and leaves with that host.
  const MEMORIAL_READABILITY_CSS = `
    .tag, .byline, .caution { font-size: 14px; line-height: 1.65; }
    .byline, .caution { color: #59452b; }
    .confidence { color: #513a20; }
    .side { background: #28251f; }
    .side h3, .channel, .side dl, .delay, .map-note, .notice,
    .clock, .cover small, .cover-source, .status, .inbox h3,
    .report-item small, .truth, .action-reasons, .read-text,
    .read-text .restrictions { font-size: 14px; line-height: 1.65; }
    .side h3, .channel, .delay, .map-note, .notice, .clock,
    .status, .inbox h3, .report-item small { color: #efd8b4; }
    .side dl { grid-template-columns: 82px minmax(0, 1fr); gap: 6px 10px; }
    .side dt { color: #e2d1b0; }
    .side dd { min-width: 0; color: #f2e3c7; }
    .event-time { font-weight: 600; }
    .cover small { color: #59452b; letter-spacing: 1px; }
    .truth, .action-reasons, .read-text, .read-text .restrictions { color: #e6d3b3; }
    .read-text summary { color: #f0d9ad; }
  `;
  let currentOwner = null;
  let currentMount = null;

  const courtV2 = (state) => state?.schema?.name === "mwe.player_court_state"
    && state.schema.version === 2;
  const text = (value, limit) => typeof value === "string" ? value.slice(0, limit) : "";
  function element(tag, className, content) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;
    return node;
  }
  function filmCredits() {
    const credits = element("details", "mwe-presentation-credits");
    credits.append(element("summary", "", "素材来源与地理边界"));
    credits.append(element("p", "", "现代 Copernicus GLO-90 2021 DSM，快照重采样至约 715 米，地形高度统一夸张 3 倍；不是 1629 年测绘或地貌复原。长城使用部分现代 OSM 记录，不代表完整古代防线。路线是叙事方向曲线，不是测绘古道；影片秒数不等于行军时间。"));
    credits.append(element("p", "", COPERNICUS_CREDIT), element("p", "", COPERNICUS_DISCLAIMER));
    credits.append(element("p", "", "© OpenStreetMap contributors / ODbL 1.0"));
    const links = element("p", "mwe-presentation-source-links");
    for (const [label, href] of [
      ["复制资产出处与 SHA-256", ASSET_ROOT + "SOURCES.md"],
      ["Copernicus DEM", "https://registry.opendata.aws/copernicus-dem/"],
      ["OpenStreetMap 署名", "https://www.openstreetmap.org/copyright"],
      ["ODbL 1.0", "https://opendatacommons.org/licenses/odbl/1-0/"],
    ]) {
      const link = element("a", "", label);
      link.href = href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      links.append(link);
    }
    credits.append(links);
    return credits;
  }

  function create(mount) {
    if (!(mount instanceof HTMLElement)) throw new TypeError("Presentation mount required");
    if (document.getElementById("mwe-root")?.contains(mount)) throw new TypeError("Presentation mount must be outside the game root");
    if (currentOwner && currentMount === mount && !currentOwner.getState().destroyed) return currentOwner;
    if (currentOwner) currentOwner.destroy();

    const life = new AbortController();
    let panelLife = null, panel = null, dialog = null, sceneMount = null, fallback = null, status = null;
    let scene = null, video = null, returnFocus = null, inertRoot = null, previousInert = false;
    let mode = "closed", destroyed = false, courtState = null, campaignId = "";
    let contentKey = "", snapshotLoads = 0, assetFailed = false;
    const cleanupErrors = [];

    function cleanup(code, operation) {
      try { operation(); } catch (_error) {
        if (!cleanupErrors.includes(code)) cleanupErrors.push(code);
      }
    }
    function pause() {
      if (scene) cleanup("scene-pause", () => scene.pause());
      if (video) cleanup("video-pause", () => video.pause());
    }
    function releaseContent() {
      pause();
      if (scene) {
        const oldScene = scene;
        scene = null;
        cleanup("scene-destroy", () => oldScene.destroy());
      }
      if (video) {
        const oldVideo = video;
        video = null;
        cleanup("video-remove-src", () => oldVideo.removeAttribute("src"));
        cleanup("video-load", () => oldVideo.load());
        cleanup("video-remove", () => oldVideo.remove());
      }
      contentKey = "";
    }
    function close() {
      releaseContent();
      if (panelLife) panelLife.abort();
      panelLife = null;
      if (panel) panel.remove();
      panel = dialog = sceneMount = fallback = status = null;
      mode = "closed";
      assetFailed = false;
      if (inertRoot) inertRoot.inert = previousInert;
      inertRoot = null;
      if (returnFocus?.isConnected) cleanup("focus-return", () => returnFocus.focus());
      returnFocus = null;
      return { status: "closed" };
    }
    function show(kind, title, note) {
      if (destroyed) return false;
      if (mode === kind && panel) return true;
      close();
      returnFocus = document.activeElement;
      inertRoot = document.getElementById("mwe-root");
      if (inertRoot && inertRoot !== mount && !inertRoot.contains(mount)) {
        previousInert = !!inertRoot.inert;
        inertRoot.inert = true;
      } else inertRoot = null;
      panelLife = new AbortController();
      panel = element("div", "mwe-presentation-overlay");
      dialog = element("section", "mwe-presentation-dialog");
      dialog.setAttribute("role", "dialog");
      dialog.setAttribute("aria-modal", "true");
      dialog.setAttribute("aria-label", title);
      dialog.setAttribute("data-presentation-mode", kind);
      const header = element("header", "mwe-presentation-header");
      const heading = element("div");
      heading.append(element("h2", "", title), element("p", "mwe-presentation-note", note));
      const closeButton = element("button", "mwe-presentation-close", "关闭");
      closeButton.type = "button";
      closeButton.setAttribute("data-presentation-close", "");
      header.append(heading, closeButton);
      status = element("p", "mwe-presentation-status");
      status.setAttribute("role", "status");
      sceneMount = element("div", "mwe-presentation-content");
      dialog.append(header, status, sceneMount);
      panel.append(dialog);
      panel.addEventListener("click", (event) => {
        if (event.target === panel || event.target?.closest?.("[data-presentation-close]")) close();
      }, { signal: panelLife.signal });
      mount.append(panel);
      mode = kind;
      closeButton.focus();
      return true;
    }
    function renderFallback(state) {
      if (fallback) fallback.remove();
      fallback = element("details", "mwe-presentation-text");
      fallback.append(element("summary", "", "朝报文字与信息边界"));
      const facts = Array.isArray(state?.briefing?.facts) ? state.briefing.facts.slice(0, 12) : [];
      if (!facts.length) fallback.append(element("p", "", "本席暂无公开朝报；没有记录不等于没有发生。"));
      for (const fact of facts) {
        const row = element("article", "mwe-presentation-fact");
        row.append(element("h3", "", text(fact?.title, 240) || "标题未公开"));
        row.append(element("p", "", text(fact?.summary, 1200) || "正文未公开"));
        const confidence = Object.hasOwn(FACT_CONFIDENCE_LABELS, fact?.confidence)
          ? FACT_CONFIDENCE_LABELS[fact.confidence] : "可信状态未公开";
        const month = Number.isSafeInteger(fact?.month) && fact.month >= 0 ? `第 ${fact.month} 月（事实记载）` : "记载月份未公开";
        const metadata = element("dl", "mwe-presentation-fact-metadata");
        metadata.append(
          element("dt", "", "可信状态"), element("dd", "mwe-presentation-confidence", confidence),
          element("dt", "", "事实记载月份"), element("dd", "mwe-presentation-fact-month", month),
        );
        row.append(metadata);
        fallback.append(row);
      }
      const limits = Array.isArray(state?.briefing?.limitations) ? state.briefing.limitations.slice(0, 8) : [];
      for (const limit of limits) fallback.append(element("p", "mwe-presentation-limit", text(limit, 300)));
      fallback.append(element("p", "mwe-presentation-limit", NOTICE));
      sceneMount.parentNode.append(fallback);
    }
    function loadMemorial() {
      if (mode !== "memorial" || !courtState) return;
      let snapshot;
      try {
        const adapter = window.MingMemorialStage;
        if (!adapter) throw new Error("Presentation asset unavailable");
        const projected = adapter.fromCourtV2(courtState, { streamId: "mwe-public-court-v2", placesByRegion: {} });
        snapshot = { ...projected, notice: NOTICE, reports: projected.reports.map((report) => ({ ...report, actions: [] })) };
        // A queue-only Player revision change is not new briefing content.
        const nextKey = JSON.stringify([snapshot.streamId, snapshot.calendarLabel, snapshot.notice, snapshot.reports]);
        if (nextKey === contentKey && scene) return;
        renderFallback(courtState);
        if (!scene) {
          assetFailed = false;
          const ownedDialog = dialog;
          scene = adapter.createMemorialStage(sceneMount, {
            assets: { desk: ASSET_ROOT + "desk-v01.png", terrain: ASSET_ROOT + "terrain.svg" },
            map: MAP,
            onIntent: () => {},
            onStatus: (receipt) => {
              if (receipt?.status === "opening" && !destroyed && mode === "memorial" && dialog === ownedDialog) {
                ownedDialog.scrollTop = 0;
              }
            },
          });
          scene.host.shadowRoot.append(element("style", "mwe-memorial-readability", MEMORIAL_READABILITY_CSS));
          const ownedScene = scene;
          Promise.resolve(ownedScene.ready).then((result) => {
            if (destroyed || mode !== "memorial" || scene !== ownedScene) return;
            if (result?.warnings?.length) {
              assetFailed = true;
              status.textContent = "御案素材暂时不可用；公开朝报文字仍可阅读。";
              fallback.open = true;
            }
          }).catch(() => {
            if (destroyed || mode !== "memorial" || scene !== ownedScene) return;
            assetFailed = true;
            status.textContent = "御案素材暂时不可用；公开朝报文字仍可阅读。";
            fallback.open = true;
          });
        }
        scene.loadSnapshot(snapshot);
        snapshotLoads += 1;
        contentKey = nextKey;
        status.textContent = assetFailed
          ? "御案素材暂时不可用；公开朝报文字仍可阅读。"
          : "展开或切换奏本仅改变本页阅读状态，不执行旨意。";
        if (assetFailed) fallback.open = true;
        if (document.hidden) scene.pause();
      } catch (_error) {
        if (scene) {
          const oldScene = scene;
          scene = null;
          cleanup("scene-destroy", () => oldScene.destroy());
        }
        contentKey = "";
        renderFallback(courtState);
        fallback.open = true;
        assetFailed = true;
        status.textContent = "御案场景暂时不可用；以下保留本局已公开朝报。";
      }
    }
    function openMemorial(state) {
      if (destroyed) return { status: "destroyed" };
      courtState = courtV2(state) ? state : null;
      if (!courtState) {
        if (mode === "memorial") close();
        return { status: "unavailable" };
      }
      show("memorial", "御案阅奏", NOTICE);
      loadMemorial();
      return { status: "opened", mode };
    }
    function openFilm() {
      if (destroyed) return { status: "destroyed" };
      if (campaignId !== "jisi_lubian") return { status: "unavailable" };
      if (document.documentElement.getAttribute("data-presentation-media") === "text-only") {
        if (!show("film", "己巳战役 · 历史背景", "本地版提供文字说明。本局战况以公开军报和游戏回执为准。")) {
          return { status: "unavailable" };
        }
        sceneMount.append(element("p", "", "己巳战役的军报随游戏进度更新。可在战役面板查看当前局势，结算后在回执查看结果。"));
        return { status: "opened", mode };
      }
      if (mode === "film" && video) return { status: "opened", mode };
      show("film", "己巳战役 · 历史背景短片", "固定历史背景演示，帮助理解地形与行军方向；不是本局战果、实际军队位置或玩家选择的回放。实际结果以游戏回执为准。");
      video = element("video", "mwe-presentation-video");
      video.controls = true;
      video.autoplay = false;
      video.preload = "none";
      video.playsInline = true;
      video.setAttribute("aria-label", "己巳战役历史背景短片，手动播放");
      video.textContent = "浏览器暂不能播放短片；本片仅作历史背景，实际结果请阅读游戏回执。";
      video.addEventListener("error", () => {
        if (mode !== "film" || destroyed) return;
        assetFailed = true;
        status.textContent = "短片暂时不可用。此片仅作历史背景；本局战况仍以公开军报和游戏回执为准。";
      }, { signal: panelLife.signal });
      video.src = ASSET_ROOT + "jisi-historical-preview.mp4";
      sceneMount.append(video);
      sceneMount.parentNode.append(filmCredits());
      status.textContent = "点击播放后才载入短片；观看、暂停和关闭均不推进游戏。";
      return { status: "opened", mode };
    }
    function sync({ courtState: nextCourt = null, campaignId: nextCampaign = "" } = {}) {
      if (destroyed) return { status: "destroyed" };
      courtState = courtV2(nextCourt) ? nextCourt : null;
      campaignId = typeof nextCampaign === "string" ? nextCampaign.slice(0, 160) : "";
      if ((mode === "memorial" && !courtState) || (mode === "film" && campaignId !== "jisi_lubian")) close();
      else if (mode === "memorial") loadMemorial();
      return { status: "synced", mode };
    }
    function reset() {
      close();
      courtState = null;
      campaignId = "";
      return { status: "reset" };
    }
    function destroy() {
      if (destroyed) return;
      reset();
      life.abort();
      destroyed = true;
      if (currentOwner === api) currentOwner = currentMount = null;
    }
    function getState() {
      let scenePendingRaf = 0;
      if (scene) cleanup("scene-state", () => { scenePendingRaf = scene.getState().pendingRaf; });
      return {
        mode, destroyed, hasScene: !!scene, hasVideo: !!video, campaignId,
        courtAvailable: !!courtState, snapshotLoads, assetFailed,
        videoPaused: video ? video.paused : true, scenePendingRaf,
        rootInert: !!inertRoot?.inert,
        // Wrapper listeners only; the original scene owns its signal/RAF/image loads.
        ownedListeners: destroyed ? 0 : 3 + (panelLife ? 1 : 0) + (video ? 1 : 0),
        cleanupErrors: [...cleanupErrors],
      };
    }
    function focusables(container) {
      const selector = "button:not([disabled]), summary, video[controls], a[href], input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]";
      const items = [];
      // Insert shadow controls at their actual host position in the Tab order.
      for (const node of container.querySelectorAll("*")) {
        if (node.closest("[hidden], [inert], [aria-hidden='true']")) continue;
        const collapsed = node.closest("details:not([open])");
        const reachable = !collapsed || (node.tagName === "SUMMARY" && node.parentNode === collapsed);
        if (reachable && node.matches(selector) && node.tabIndex !== -1) items.push(node);
        if (reachable && node.shadowRoot) items.push(...focusables(node.shadowRoot));
      }
      return items;
    }
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && mode !== "closed") { event.preventDefault(); close(); }
      if (event.key === "Tab" && panel) {
        const items = focusables(panel);
        let active = document.activeElement;
        while (active?.shadowRoot?.activeElement) active = active.shadowRoot.activeElement;
        const index = items.indexOf(active);
        if (items.length && (index < 0 || (event.shiftKey ? index === 0 : index === items.length - 1))) {
          event.preventDefault();
          items[event.shiftKey ? items.length - 1 : 0].focus();
        }
      }
    }, { signal: life.signal });
    document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); }, { signal: life.signal });
    window.addEventListener("pagehide", destroy, { once: true, signal: life.signal });
    const api = Object.freeze({ openMemorial, openFilm, sync, close, reset, destroy, getState });
    currentOwner = api;
    currentMount = mount;
    return api;
  }

  window.MWEPresentation = Object.freeze({ create });
})();
