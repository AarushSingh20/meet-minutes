// Content script on meet.google.com. Records WHO is speaking and WHEN, by
// reading the name shown on Meet's live captions. The backend later matches
// these names to Deepgram's "Speaker 1/2/..." by timestamp.
//
// Meet changes its page structure without notice, so everything that touches
// the page is in this one file. If names stop appearing, only this file needs
// fixing. Debug: in the Meet tab's console run  __meetMinutesDebug()
(() => {
    if (window.__meetMinutesLoaded) return;
    window.__meetMinutesLoaded = true;

    const REGION_SELECTORS = [
        '[role="region"][aria-label*="aption" i]',
        '[aria-label="Captions"]',
    ];

    let rec = null; // { startedAt, events: [{t, name}], lastName, lastT }

    function captionsRegion() {
        for (const sel of REGION_SELECTORS) {
            const el = document.querySelector(sel);
            if (el) return el;
        }
        return null;
    }

    // The newest caption block = the person who spoke last. Each block has an
    // avatar <img>; walk up from the last avatar to the biggest element that
    // still contains only that one avatar.
    function latestBlock(region) {
        const imgs = region.querySelectorAll("img");
        if (imgs.length) {
            let node = imgs[imgs.length - 1];
            let block = node.parentElement;
            while (node.parentElement && node.parentElement !== region &&
                node.parentElement.querySelectorAll("img").length === 1) {
                node = node.parentElement;
                block = node;
            }
            return block;
        }
        return region.lastElementChild;
    }

    function currentSpeaker() {
        const region = captionsRegion();
        if (!region) return null;
        const block = latestBlock(region);
        if (!block) return null;
        const first = (block.innerText || "").split("\n").map((s) => s.trim()).find(Boolean);
        if (!first || first.length > 60) return null;
        return first;
    }

    function tick() {
        if (!rec) return;
        const name = currentSpeaker();
        if (!name) return;
        const now = Date.now();
        if (name !== rec.lastName || now - rec.lastT >= 1000) {
            rec.events.push({ t: +((now - rec.startedAt) / 1000).toFixed(2), name });
            rec.lastName = name;
            rec.lastT = now;
        }
    }

    let timer = null;
    new MutationObserver(() => {
        if (!rec || timer) return;
        timer = setTimeout(() => { timer = null; tick(); }, 400);
    }).observe(document.body, { subtree: true, childList: true, characterData: true });

    // ---- Auto-stop: detect that the call has ended -------------------------
    // The "Leave call" button disappears AND Meet shows its post-call screen.
    // Both must be true, so recording never stops by mistake during a call.
    const ENDED_TEXT = /you left the meeting|you've left the meeting|you left the call|call ended|rejoin|return to home screen/i;

    function leaveButton() {
        return document.querySelector('button[aria-label*="Leave call" i]');
    }

    function checkEnded() {
        if (!rec || rec.ended) return;
        if (leaveButton()) { rec.seenInCall = true; return; }
        if (!rec.seenInCall) return;
        if (!ENDED_TEXT.test(document.body.innerText || "")) return;
        rec.ended = true;
        chrome.runtime.sendMessage({ target: "background", type: "meetingEnded", events: rec.events }).catch(() => { });
    }
    setInterval(checkEnded, 2000);

    // Turn captions on if they are off (works for the English Meet UI only).
    function enableCaptions() {
        if (captionsRegion()) return;
        const btn = [...document.querySelectorAll("button[aria-label]")]
            .find((b) => /turn on captions/i.test(b.getAttribute("aria-label")));
        if (btn) btn.click();
    }

    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
        if (msg.target !== "content") return;
        if (msg.type === "start") {
            rec = { startedAt: msg.startedAt, events: [], lastName: null, lastT: 0, seenInCall: false, ended: false };
            setTimeout(enableCaptions, 1500);
            sendResponse({ ok: true });
        } else if (msg.type === "stop") {
            const events = rec ? rec.events : [];
            rec = null;
            sendResponse({ ok: true, events });
        }
    });

    window.__meetMinutesDebug = () => ({
        captionsFound: !!captionsRegion(),
        speakerNow: currentSpeaker(),
        recording: !!rec,
        inCall: !!leaveButton(),
        seenInCall: rec ? rec.seenInCall : null,
        events: rec ? rec.events.slice(-10) : [],
    });
})();