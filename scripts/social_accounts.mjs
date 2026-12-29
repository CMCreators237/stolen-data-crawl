import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const OUT = path.join(ROOT, "out", "social");
const EVID = path.join(OUT, "evidence");
const SOCIAL_OUT = path.join(OUT, "social-out");
fs.mkdirSync(EVID, { recursive: true });
fs.mkdirSync(path.join(SOCIAL_OUT, "sessions"), { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nowIso = () => new Date().toISOString().replace(/\.\d+Z$/, "Z");
const readJson = (p, d = {}) => { try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return d; } };
const writeJson = (p, o) => { fs.mkdirSync(path.dirname(p), { recursive: true }); fs.writeFileSync(p, JSON.stringify(o, null, 2)); };
const socialCfg = readJson(path.join(ROOT, "config", "social.json"), {});
const vpnCfg = readJson(path.join(ROOT, "config", "vpn.json"), {});
const campaignCfg = readJson(path.join(ROOT, "config", "campaign.json"), {});
const DURATION_SEC = Number(process.env.SOCIAL_DURATION_SEC || 3300);
const START = Date.now();
const DEADLINE = START + DURATION_SEC * 1000;
const RUN_ID = String(process.env.GITHUB_RUN_ID || "local");
const B64 = (s) => Buffer.from(String(s || "")).toString("base64");
const rand = (min, max) => Math.floor(Math.random() * (max - min + 1)) + min;

const VPN_BY_LABEL = Object.fromEntries((vpnCfg.locations || []).map((l) => [l.label, l]));
const accounts = [];
const mailboxes = {};
const mailSeen = new Map();

function shLog(msg) { console.log("[" + nowIso() + "] " + msg); }

function recordVpn(label, result, persona) {
  const loc = VPN_BY_LABEL[label] || {};
  return {
    platform: persona.platform,
    worker: "social",
    location: label,
    egress_ip: result?.egress_ip || null,
    country: result?.geo?.country || loc.country || null,
    city: result?.geo?.city || loc.city || null,
    vpn_fallback: !!result?.vpn_fallback,
    at: nowIso(),
  };
}

function connectVpn(label) {
  try {
    const out = execFileSync("python3", ["scripts/vpn.py", "connect", "--location", label, "--worker", "social", "--record", "out/social/ip-locations.json"], { cwd: ROOT, encoding: "utf8", timeout: 130000, maxBuffer: 4 * 1024 * 1024 });
    const line = out.trim().split("\n").pop();
    const res = JSON.parse(line);
    shLog(`VPN ${label} -> ${res.egress_ip || "?"} ${(res.geo || {}).country || "?"} health=${res.health}`);
    return res;
  } catch (e) {
    const text = String(e.stdout || e.message || "");
    shLog(`VPN ${label} failed: ${text.slice(-200)}`);
    try {
      const line = text.trim().split("\n").pop();
      const res = JSON.parse(line);
      res.vpn_fallback = true;
      return res;
    } catch { return { label, vpn_fallback: true, health: "connect_failed" }; }
  }
}

async function mailApi(provider, method, endpoint, token, body) {
  const base = provider === "mail.gw" ? "https://api.mail.gw" : "https://api.mail.tm";
  const headers = { "Content-Type": "application/json", "Accept": "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  const res = await fetch(base + endpoint, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const text = await res.text();
  let data = null;
  try { data = JSON.parse(text); } catch { data = { raw: text }; }
  if (!res.ok) throw new Error(`${provider} ${method} ${endpoint} HTTP ${res.status}: ${text.slice(0, 200)}`);
  return data;
}

async function createMailbox(persona) {
  const local = (persona.email_local || (persona.first_name + "." + persona.last_name).toLowerCase()).toLowerCase().replace(/[^a-z0-9._-]/g, "");
  const pass = (persona.password || "Mailbox-Pass-2026!") + "m";
  for (const provider of ["mail.tm", "mail.gw"]) {
    try {
      const domains = await mailApi(provider, "GET", "/domains?page=1", null);
      const members = domains["hydra:member"] || domains.members || [];
      const dom = members.find((d) => d.isActive !== false && d.isPrivate !== true) || members[0];
      if (!dom) continue;
      const address = `${local}@${dom.domain}`;
      try { await mailApi(provider, "POST", "/accounts", null, { address, password: pass }); } catch (e) { if (!String(e.message).includes("422") && !String(e.message).includes("409")) throw e; }
      const tok = await mailApi(provider, "POST", "/token", null, { address, password: pass });
      return { provider, email: address, password: pass, token: tok.token, tokenAt: Date.now() };
    } catch (e) {
      shLog(`mailbox ${provider} failed for ${persona.platform}: ${String(e.message).slice(0, 160)}`);
    }
  }
  // Guerrilla Mail fallback (mail.tm/mail.gw often have no domains or are unreachable)
  // Retry: right after a VPN reconnect DNS/TLS can fail transiently for a few seconds.
  const localAlnum = local.replace(/[^a-z0-9]/g, "") || ("user" + rand(1000, 9999));
  const base = "https://api.guerrillamail.com/ajax.php";
  for (let attempt = 0; attempt < 4; attempt++) {
    try {
      if (attempt > 0) await sleep(2500);
      const r1 = await (await fetch(`${base}?f=get_email_address&lang=en&site=guerrillamail.com`, { signal: AbortSignal.timeout(15000) })).json();
      let sid = r1.sid_token, addr = r1.email_addr || "";
      if (!sid || !addr) throw new Error("empty get_email_address response");
      const r2 = await (await fetch(`${base}?f=set_email_user&email_user=${encodeURIComponent(localAlnum)}&lang=en&site=guerrillamail.com&sid_token=${sid}`, { signal: AbortSignal.timeout(15000) })).json();
      if (r2.email_addr) addr = r2.email_addr;
      if (r2.sid_token) sid = r2.sid_token;
      const mb = { provider: "guerrillamail", email: addr, password: pass, token: sid, tokenAt: Date.now() };
      try {
        const lst = await (await fetch(`${base}?f=check_email&seq=0&sid_token=${sid}`, { signal: AbortSignal.timeout(12000) })).json();
        const key = persona.platform + "|" + addr;
        mailSeen.set(key, new Set((lst.list || []).map((m) => String(m.mail_id))));
      } catch {}
      shLog(`mailbox guerrillamail for ${persona.platform}: ${addr} (attempt ${attempt + 1})`);
      return mb;
    } catch (e) {
      shLog(`mailbox guerrillamail attempt ${attempt + 1} failed for ${persona.platform}: ${String(e.message).slice(0, 120)}`);
    }
  }
  return { provider: "none", email: `${local}@mail.tm`, password: pass, token: null };
}

async function refreshMailToken(mb) {
  if (!mb || mb.provider === "none") return mb;
  if (mb.token && Date.now() - mb.tokenAt < 25 * 60 * 1000) return mb;
  try {
    const tok = await mailApi(mb.provider, "POST", "/token", null, { address: mb.email, password: mb.password });
    mb.token = tok.token; mb.tokenAt = Date.now();
  } catch (e) { shLog("mail token refresh failed: " + e.message.slice(0, 100)); }
  return mb;
}

function extractCode(text) {
  if (!text) return null;
  const patterns = [/(?:code|otp|verification|verify|pin)[^0-9]{0,30}(\d{4,8})/i, /\b(\d{6})\b/, /\b(\d{4,8})\b/];
  for (const re of patterns) { const m = String(text).match(re); if (m) return m[1]; }
  return null;
}

async function pollOtp(mb, platform, timeoutSec = 80) {
  if (!mb || !mb.token) return null;
  const deadline = Date.now() + timeoutSec * 1000;
  const seenKey = platform + "|" + mb.email;
  if (!mailSeen.has(seenKey)) mailSeen.set(seenKey, new Set());
  const seen = mailSeen.get(seenKey);
  if (mb.provider === "guerrillamail") {
    const gbase = "https://api.guerrillamail.com/ajax.php";
    while (Date.now() < deadline) {
      try {
        const lst = await (await fetch(`${gbase}?f=check_email&seq=0&sid_token=${mb.token}`, { signal: AbortSignal.timeout(12000) })).json();
        for (const m of (lst.list || [])) {
          const id = String(m.mail_id);
          if (seen.has(id)) continue;
          seen.add(id);
          let body = [m.mail_subject, m.mail_excerpt].filter(Boolean).join("\n");
          try {
            const det = await (await fetch(`${gbase}?f=fetch_email&email_id=${id}&sid_token=${mb.token}`, { signal: AbortSignal.timeout(12000) })).json();
            body = [det.mail_subject, det.mail_body || det.mail_excerpt].filter(Boolean).join("\n");
          } catch {}
          const code = extractCode(body) || extractCode(m.mail_subject || "");
          if (code) { shLog(`OTP for ${platform}: ${code}`); return code; }
        }
      } catch (e) { shLog(`OTP poll guerrillamail ${platform}: ${String(e.message).slice(0, 100)}`); }
      await sleep(4500);
    }
    return null;
  }
  while (Date.now() < deadline) {
    mb = await refreshMailToken(mb);
    try {
      const list = await mailApi(mb.provider, "GET", "/messages?page=1", mb.token);
      const msgs = list["hydra:member"] || list.members || [];
      for (const m of msgs) {
        if (seen.has(m.id)) continue;
        seen.add(m.id);
        let detail = m;
        try { detail = await mailApi(mb.provider, "GET", "/messages/" + m.id, mb.token); } catch {}
        const text = [detail.subject, detail.text, detail.html, (detail.intro || "")].filter(Boolean).join("\n");
        const code = extractCode(text) || extractCode(m.subject || "");
        if (code) { shLog(`OTP for ${platform}: ${code}`); return code; }
        if (detail.verificationCode) return detail.verificationCode;
        if (detail.content) return extractCode(JSON.stringify(detail.content));
      }
    } catch (e) { shLog(`OTP poll ${platform}: ${String(e.message).slice(0, 100)}`); }
    await sleep(4500);
  }
  return null;
}

async function fillFirst(page, selectors, value) {
  for (const sel of selectors) {
    try {
      const el = page.locator(sel).first();
      if (await el.count() && await el.isVisible({ timeout: 1500 }).catch(() => false)) {
        await el.click({ timeout: 2500 }).catch(() => {});
        await el.fill("", { timeout: 2500 }).catch(() => {});
        await el.type(String(value), { delay: rand(40, 110), timeout: 8000 });
        return true;
      }
    } catch {}
  }
  return false;
}

async function clickFirst(page, selectors) {
  for (const sel of selectors) {
    try {
      const el = page.locator(sel).first();
      if (await el.count() && await el.isVisible({ timeout: 1500 }).catch(() => false)) {
        await el.click({ timeout: 4000 }).catch(() => {});
        return true;
      }
    } catch {}
  }
  return false;
}

async function clickText(page, patterns) {
  for (const pat of patterns) {
    try {
      const loc = page.getByText(pat, { exact: false }).first();
      if (await loc.count() && await loc.isVisible({ timeout: 1500 }).catch(() => false)) {
        await loc.click({ timeout: 4000 }).catch(() => {});
        return true;
      }
    } catch {}
  }
  return false;
}

async function hasCaptcha(page) {
  try {
    const text = (await page.locator("body").innerText({ timeout: 4000 })).toLowerCase();
    if (/verify you are human|are you a robot|prove you(?:'re| are) human|complete the security check|arkose|funcaptcha/.test(text)) return true;
    if (await page.locator('iframe[src*="captcha"], iframe[title*="captcha"], .g-recaptcha, [data-sitekey]').count()) return true;
  } catch {}
  return false;
}

async function screenshot(page, name) {
  const p = path.join(EVID, name.replace(/[^a-zA-Z0-9_.-]/g, "_") + ".png");
  try { await page.screenshot({ path: p, fullPage: false, timeout: 15000 }); } catch {}
  return p;
}

function parseDob(dob) { const [y, m, d] = dob.split("-"); return { y: Number(y), m: Number(m), d: Number(d), monthName: new Date(Number(y), Number(m) - 1, Number(d)).toLocaleString("en-US", { month: "long" }) }; }

async function fillDobSelects(page, dob) {
  const { y, m, d, monthName } = parseDob(dob);
  const sels = await page.locator("select").all();
  for (const s of sels) {
    const name = ((await s.getAttribute("name")) || "") + " " + ((await s.getAttribute("id")) || "") + " " + ((await s.getAttribute("aria-label")) || "") + " " + ((await s.getAttribute("title")) || "");
    const low = name.toLowerCase();
    try {
      if (/(month|birthday_month|birth_month)/.test(low)) await s.selectOption({ label: monthName }).catch(() => s.selectOption(String(m)).catch(() => {}));
      else if (/(day|birthday_day|birth_day)/.test(low)) {
        const opts = await s.locator("option").allTextContents();
        const pick = opts.find((o) => o.trim() === String(d) || o.trim() === String(d).padStart(2, "0"));
        if (pick) await s.selectOption({ label: pick }).catch(() => {}); else await s.selectOption(String(d)).catch(() => {});
      } else if (/(year|birthday_year|birth_year)/.test(low)) await s.selectOption(String(y)).catch(() => {});
    } catch {}
  }
}

async function signupReddit(page, persona, mb) {
  await page.goto("https://www.reddit.com/register/", { waitUntil: "domcontentloaded", timeout: 35000 });
  await sleep(rand(1800, 3000));
  await clickText(page, [/Alle akzeptieren/i, /Accept all/i, /Accept All/i]);
  await sleep(600);
  await fillFirst(page, ["input[name=email]", "input[type=email]", "#reg-email", "input[placeholder*='E-Mail' i]", "input[placeholder*='email' i]"], mb.email);
  await sleep(rand(500, 1100));
  await clickFirst(page, ["button[type=submit]", "button:has-text('Weiter')", "button:has-text('Continue')", "button:has-text('Next')"]);
  await sleep(rand(2200, 3500));
  await fillFirst(page, ["input[name=username]", "input[name=user]", "#reg-username", "input[placeholder*='Username' i]"], persona.handle);
  await fillFirst(page, ["input[name=password]", "input[name=passwd]", "#reg-password", "input[type=password]"], persona.password);
  await sleep(rand(500, 1000));
  await clickFirst(page, ["button[type=submit]", "button:has-text('Weiter')", "button:has-text('Continue')", "button:has-text('Sign Up')", "button:has-text('Registrieren')", "#registerbtn"]);
  await sleep(rand(4000, 6000));
  const cap = await hasCaptcha(page);
  const cookies = await page.context().cookies();
  const logged = cookies.some((c) => c.name === "reddit_session") || !/register|login/.test(page.url());
  return { logged, captcha: cap, otp_required: false };
}

async function signupTwitter(page, persona, mb) {
  await page.goto("https://x.com/i/flow/signup", { waitUntil: "domcontentloaded", timeout: 35000 });
  await sleep(rand(2500, 4500));
  await clickText(page, [/Create account/i, /Sign up/i]);
  await sleep(rand(2000, 3500));
  await fillFirst(page, ["input[name=name]", "input[autocomplete=name]", "input[aria-label='Name']"], persona.display_name);
  await fillFirst(page, ["input[name=email]", "input[autocomplete=email]", "input[aria-label='Email']"], mb.email);
  await clickText(page, [/^Next$/i, /Next/i]);
  await sleep(rand(1500, 3000));
  // DOB flow
  await fillDobSelects(page, persona.dob);
  for (const [label, val] of [[/Month/i, null], [/Day/i, null], [/Year/i, null]]) {}
  try {
    const combos = await page.locator("[role=combobox], select").all();
    if (combos.length >= 3) {
      const h = parseDob(persona.dob);
      await combos[0].click().catch(() => {});
      await page.getByText(h.monthName, { exact: true }).first().click({ timeout: 4000 }).catch(() => {});
      await combos[1].click().catch(() => {});
      await page.getByText(String(h.d), { exact: true }).first().click({ timeout: 4000 }).catch(() => {});
      await combos[2].click().catch(() => {});
      await page.getByText(String(h.y), { exact: true }).first().click({ timeout: 4000 }).catch(() => {});
    }
  } catch {}
  await clickText(page, [/^Next$/i, /Next/i]);
  await sleep(rand(1500, 2500));
  // phone may be demanded: try skip/next
  await clickText(page, [/Skip/i, /Use email/i, /Next/i]);
  await sleep(rand(1200, 2200));
  let otp = null;
  let otpReq = false;
  if (/verification|code|confirm/i.test(await page.locator("body").innerText().catch(() => ""))) {
    otpReq = true;
    otp = await pollOtp(mb, "twitter", 60);
    if (otp) { await fillFirst(page, ["input[name=verification_code]", "input[autocomplete=one-time-code]", "input[inputmode=numeric]", "input[type=text]"], otp); await clickText(page, [/Next/i, /Verify/i]); await sleep(3000); }
  }
  await fillFirst(page, ["input[name=password]", "input[autocomplete=new-password]", "input[type=password]"], persona.password);
  await clickText(page, [/^Next$/i, /Next/i, /Sign up/i]);
  await sleep(rand(3000, 5000));
  const cookies = await page.context().cookies();
  const logged = cookies.some((c) => ["auth_token", "ct0"].includes(c.name));
  const cap = await hasCaptcha(page);
  return { logged, captcha: cap, otp_required: otpReq, otp_verified: !!otp };
}

async function signupInstagram(page, persona, mb) {
  await page.goto("https://www.instagram.com/accounts/emailsignup/", { waitUntil: "domcontentloaded", timeout: 35000 });
  await sleep(rand(2500, 4000));
  await clickText(page, [/Allow all cookies/i, /Only allow essential/i, /Accept/i]);
  await sleep(800);
  await clickText(page, [/Sign up with email/i, /Mit E-Mail registrieren/i, /Continue with email/i]);
  await sleep(rand(1500, 2500));
  await fillFirst(page, ["input[name=email]", "input[type=email]", "input[aria-label='Email']", "input[aria-label='E-Mail']"], mb.email);
  await sleep(rand(400, 900));
  await clickFirst(page, ["button[type=submit]", "button:has-text('Next')", "button:has-text('Weiter')", "button:has-text('Continue')"]);
  await sleep(rand(1800, 3000));
  await fillFirst(page, ["input[name=fullName]", "input[name=full_name]", "input[aria-label='Full name']", "input[aria-label='Full Name']", "input[placeholder*='Full name' i]"], persona.display_name);
  await fillFirst(page, ["input[name=username]", "input[aria-label='Username']", "input[placeholder*='Username' i]"], persona.handle);
  await fillFirst(page, ["input[name=password]", "input[type=password]", "input[aria-label='Password']"], persona.password);
  await sleep(rand(400, 900));
  await clickFirst(page, ["button[type=submit]", "button:has-text('Next')", "button:has-text('Weiter')", "button:has-text('Sign up')", "button:has-text('Sign Up')"]);
  await sleep(rand(3000, 4500));
  let otp = null; let otpReq = false;
  for (let step = 0; step < 3; step++) {
    const body = await page.locator("body").innerText().catch(() => "");
    if (/confirm|verification|security code|bestätigungscode/i.test(body)) {
      otpReq = true; otp = await pollOtp(mb, "instagram", 75);
      if (otp) { await fillFirst(page, ["input[name=email_confirmation_code]", "input[aria-label*='code' i]", "input[inputmode=numeric]", "input[type=text]", "input[type=tel]"], otp); await clickText(page, [/Next/i, /Weiter/i, /Confirm/i, /Submit/i]); await sleep(3500); continue; }
    }
    if (/birthday|birth date|Geburtsdatum|date of birth/i.test(body)) {
      await fillDobSelects(page, persona.dob);
      await clickText(page, [/Next/i, /Weiter/i, /Sign up/i, /Submit/i]);
      await sleep(3000);
      continue;
    }
    break;
  }
  const cookies = await page.context().cookies();
  const logged = cookies.some((c) => c.name === "sessionid");
  const cap = await hasCaptcha(page);
  return { logged, captcha: cap, otp_required: otpReq, otp_verified: !!otp };
}

async function signupFacebook(page, persona, mb) {
  await page.goto("https://m.facebook.com/reg/", { waitUntil: "domcontentloaded", timeout: 35000 });
  await sleep(rand(2000, 3500));
  await fillFirst(page, ["input[name=firstname]", "#firstname"], persona.first_name);
  await fillFirst(page, ["input[name=lastname]", "#lastname"], persona.last_name);
  await fillFirst(page, ["input[name=reg_email__]", "#reg_email__"], mb.email);
  await fillFirst(page, ["input[name=reg_email_confirmation__]", "#reg_email_confirmation__"], mb.email);
  await fillFirst(page, ["input[name=reg_passwd__]", "#reg_passwd__"], persona.password);
  const h = parseDob(persona.dob);
  await page.locator("select[name=birthday_month], #birthday_month").first().selectOption(String(h.m)).catch(async () => { await page.locator("select[name=birthday_month], #birthday_month").first().selectOption({ label: h.monthName }).catch(() => {}); });
  await page.locator("select[name=birthday_day], #birthday_day").first().selectOption(String(h.d)).catch(() => {});
  await page.locator("select[name=birthday_year], #birthday_year").first().selectOption(String(h.y)).catch(() => {});
  await clickFirst(page, ["input[type=radio][value='1']", "input[type=radio][value='2']"]);
  await clickFirst(page, ["button[name=websubmit]", "button[type=submit]", "#reg_form_box button"]);
  await sleep(rand(4000, 6000));
  let otp = null; let otpReq = false;
  const body = await page.locator("body").innerText().catch(() => "");
  if (/confirm|code|verification/i.test(body)) {
    otpReq = true; otp = await pollOtp(mb, "facebook", 60);
    if (otp) { await fillFirst(page, ["input[name=code]", "input[inputmode=numeric]", "input[type=text]"], otp); await clickFirst(page, ["button[type=submit]", "button:has-text('Continue')"]); await sleep(3500); }
  }
  const cookies = await page.context().cookies();
  const logged = cookies.some((c) => ["c_user", "xs"].includes(c.name));
  const cap = await hasCaptcha(page);
  return { logged, captcha: cap, otp_required: otpReq, otp_verified: !!otp };
}

async function signupTelegram(page, persona, mb) {
  await page.goto("https://web.telegram.org/a/", { waitUntil: "domcontentloaded", timeout: 35000 });
  await sleep(rand(2500, 4500));
  const phone = process.env.SIGNUP_PHONE || "";
  if (!phone) return { logged: false, captcha: false, otp_required: true, otp_verified: false, reason: "blocked_phone: no SIGNUP_PHONE secret; Telegram requires phone+SMS OTP" };
  await clickText(page, [/Log in by phone/i, /Log in/i, /Start Messaging/i]);
  await sleep(1500);
  await fillFirst(page, ["input[name=phone]", "input[type=tel]", "input[placeholder*='phone' i]"], phone);
  await clickText(page, [/^Next$/i, /Next/i]);
  await sleep(4000);
  return { logged: false, captcha: await hasCaptcha(page), otp_required: true, otp_verified: false, reason: "blocked_phone: SMS OTP required; entered SIGNUP_PHONE and waiting for SMS" };
}

async function signupTikTok(page, persona, mb) {
  await page.goto("https://www.tiktok.com/signup", { waitUntil: "domcontentloaded", timeout: 35000 });
  await sleep(rand(2500, 4500));
  await clickText(page, [/Use phone or email/i, /Email/i, /Sign up with email/i]);
  await sleep(1500);
  await fillFirst(page, ["input[name=email]", "input[type=email]", "input[placeholder*='email' i]"], mb.email);
  await fillFirst(page, ["input[name=password]", "input[type=password]", "input[placeholder*='password' i]"], persona.password);
  await clickText(page, [/Send code/i, /Sign up/i, /Next/i, /Continue/i]);
  await sleep(rand(2500, 4000));
  let otp = null; let otpReq = true;
  otp = await pollOtp(mb, "tiktok", 70);
  if (otp) {
    await fillFirst(page, ["input[name=code]", "input[placeholder*='code' i]", "input[inputmode=numeric]", "input[type=text]"], otp);
    await clickText(page, [/Next/i, /Continue/i, /Sign up/i, /Verify/i]);
    await sleep(3500);
  }
  await fillDobSelects(page, persona.dob).catch(() => {});
  const cookies = await page.context().cookies();
  const logged = cookies.some((c) => ["sessionid", "sessionid_ss", "sid_tt"].includes(c.name));
  const cap = await hasCaptcha(page);
  return { logged, captcha: cap, otp_required: otpReq, otp_verified: !!otp };
}

async function uploadAvatarAndBio(page, persona, platform) {
  const file = path.resolve(ROOT, persona.avatar || "");
  const urls = {
    reddit: "https://old.reddit.com/prefs/",
    twitter: "https://x.com/settings/profile",
    instagram: "https://www.instagram.com/accounts/edit/",
    facebook: "https://www.facebook.com/me",
    telegram: "https://web.telegram.org/a/",
    tiktok: "https://www.tiktok.com/profile",
  };
  let uploaded = false;
  let bioSet = false;
  try {
    await page.goto(urls[platform] || urls.twitter, { waitUntil: "domcontentloaded", timeout: 30000 });
    await sleep(rand(2000, 3500));
    // fill bio/display name fields where present
    try {
      const bioInputs = page.locator("textarea[name*=bio i], textarea[aria-label*=bio i], textarea[name=description], textarea[placeholder*='bio' i], textarea");
      if (await bioInputs.count()) {
        await bioInputs.first().fill(persona.bio, { timeout: 3000 });
        bioSet = true;
      }
    } catch {}
    try {
      const nameInputs = page.locator("input[name*=name i], input[name=fullName], input[aria-label*='name' i]");
      if (await nameInputs.count()) {
        const el = nameInputs.first();
        if (await el.isVisible().catch(() => false)) { await el.fill(persona.display_name, { timeout: 3000 }); }
      }
    } catch {}
    // avatar upload
    try {
      const inputs = page.locator("input[type=file]");
      if (await inputs.count() && fs.existsSync(file)) {
        await inputs.first().setInputFiles(file, { timeout: 8000 });
        await sleep(rand(1800, 3000));
        uploaded = true;
      }
    } catch {}
    await clickText(page, [/Save changes/i, /^Save$/i, /Save/i, /Apply/i]);
    await sleep(rand(1800, 3000));
    await screenshot(page, `${platform}-profile-${persona.handle}`);
  } catch (e) {
    shLog(`avatar/bio ${platform} error: ${String(e.message).slice(0, 160)}`);
  }
  return { uploaded, bioSet };
}

const SIGNUP_FNS = { reddit: signupReddit, twitter: signupTwitter, instagram: signupInstagram, facebook: signupFacebook, telegram: signupTelegram, tiktok: signupTikTok };

async function withTimeout(promise, ms, label) {
  let timer;
  const timeout = new Promise((_, rej) => { timer = setTimeout(() => rej(new Error("timeout: " + label)), ms); });
  try { return await Promise.race([promise, timeout]); } finally { clearTimeout(timer); }
}

async function main() {
  let chromium;
  try { ({ chromium } = await import("playwright")); } catch (e) { shLog("playwright import failed: " + e.message); }
  const ipAssignments = readJson(path.join(OUT, "ip-locations.json"), { locations: {}, assignments: [] });
  const personas = socialCfg.personas || [];
  for (let i = 0; i < personas.length; i++) {
    const persona = personas[i];
    if (Date.now() >= DEADLINE - 60000) {
      accounts.push({ platform: persona.platform, handle: persona.handle, email: "", email_type: "none", otp_verified: false, status: "blocked_other", reason: "campaign deadline reached before signup", avatar_uploaded: false, created_at: nowIso(), vpn_location: persona.vpn, vpn_country: (VPN_BY_LABEL[persona.vpn] || {}).country, records_produced: 0 });
      continue;
    }
    const scheduleMin = Number((socialCfg.signup_schedule_min || {})[persona.platform] || 0);
    const targetMs = START + scheduleMin * 60 * 1000;
    if (targetMs > Date.now() && targetMs < DEADLINE - 240000) {
      const waitMs = Math.min(targetMs - Date.now(), 120000);
      shLog(`waiting ${Math.round(waitMs / 1000)}s for scheduled ${persona.platform}`);
      await sleep(waitMs);
    }
    let vpnResult = connectVpn(persona.vpn);
    let vpnEntry = recordVpn(persona.vpn, vpnResult, persona);
    if (vpnResult?.health !== "ok") {
      // try next FastVPN location once and record actual location
      const labels = (vpnCfg.locations || []).map((l) => l.label).filter((l) => l !== persona.vpn);
      for (const alt of labels) {
        const altRes = connectVpn(alt);
        if (altRes?.health === "ok") { vpnResult = altRes; vpnEntry = recordVpn(alt, altRes, persona); break; }
      }
    }
    const mb = await createMailbox(persona);
    mailboxes[persona.platform] = mb;
    shLog(`${persona.platform}: mailbox ${mb.email} (${mb.provider}) vpn=${vpnEntry.location} ${vpnEntry.egress_ip || ""}`);
    let account = {
      platform: persona.platform, handle: persona.handle, display_name: persona.display_name,
      email: mb.email, email_type: mb.provider === "none" ? "temp" : "temp", email_provider: mb.provider,
      otp_verified: false, status: "blocked_other", reason: "",
      vpn_location: vpnEntry.location, vpn_country: vpnEntry.country || (VPN_BY_LABEL[persona.vpn] || {}).country || "",
      vpn_city: vpnEntry.city || (VPN_BY_LABEL[persona.vpn] || {}).city || "",
      vpn_ip: vpnEntry.egress_ip || "", vpn_fallback: !!vpnEntry.vpn_fallback,
      avatar_uploaded: false, avatar_reason: "", bio_set: false,
      created_at: nowIso(), records_produced: 0,
    };
    let context = null;
    let page = null;
    let result = { logged: false, captcha: false, otp_required: false, otp_verified: false };
    if (chromium) {
      try {
        const url = (socialCfg.signup_urls || {})[persona.platform] || "";
        const mobile = persona.platform === "instagram" || persona.platform === "facebook";
        const ua = mobile
          ? "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
          : "Mozilla/5.0 (" + (persona.country_code === "DE" ? "Windows NT 10.0; Win64; x64" : persona.country_code === "GB" ? "Macintosh; Intel Mac OS X 10_15_7" : "X11; Linux x86_64") + ") AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36";
        context = await chromium.launchPersistentContext(path.join(SOCIAL_OUT, "sessions", persona.platform + "-profile"), {
          headless: true,
          userAgent: ua,
          locale: persona.locale,
          timezoneId: persona.timezone,
          viewport: mobile ? { width: 390, height: 844 } : { width: 1280, height: 860 },
          screen: mobile ? { width: 390, height: 844 } : { width: 1280, height: 860 },
          args: ["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-dev-shm-usage"],
        });
        await context.addInitScript(() => {
          Object.defineProperty(navigator, "webdriver", { get: () => undefined });
          Object.defineProperty(navigator, "languages", { get: () => ["en-US", "en"] });
        });
        page = context.pages()[0] || await context.newPage();
        page.setDefaultTimeout(20000);
        // browse briefly before signup (human-like)
        try { await page.goto(url, { waitUntil: "domcontentloaded", timeout: 30000 }); await sleep(rand(1200, 2500)); await page.mouse.move(rand(100, 900), rand(100, 600)); await page.mouse.wheel(0, rand(200, 600)); await sleep(rand(800, 1600)); } catch {}
        result = await withTimeout(SIGNUP_FNS[persona.platform](page, persona, mb), Number(socialCfg.per_platform_timeout_sec || 420) * 1000, persona.platform);
        account.otp_verified = !!result.otp_verified;
        if (result.logged) {
          account.status = result.otp_verified || !result.otp_required ? "active" : "email_unverified";
          account.reason = result.otp_required && !result.otp_verified ? "signed up but email OTP not confirmed" : "signed up/session cookie present";
        } else if (result.reason) {
          account.status = result.reason.startsWith("blocked_phone") ? "blocked_phone" : "blocked_other";
          account.reason = result.reason;
        } else if (result.captcha) {
          account.status = "blocked_captcha";
          account.reason = "captcha challenge on signup";
        } else if (result.otp_required && !result.otp_verified) {
          account.status = "email_unverified";
          account.reason = "OTP not received/confirmed within poll window";
        } else {
          account.status = "blocked_other";
          account.reason = "signup did not yield session cookie";
        }
        await screenshot(page, `${persona.platform}-signup-${account.status}`);
        if (account.status === "active") {
          const up = await withTimeout(uploadAvatarAndBio(page, persona, persona.platform), 90000, persona.platform + "-avatar").catch((e) => ({ uploaded: false, bioSet: false, err: String(e.message).slice(0, 100) }));
          account.avatar_uploaded = !!up.uploaded;
          account.bio_set = !!up.bioSet;
          account.avatar_reason = up.uploaded ? "file input accepted avatar" : (up.err || "no avatar file input found on profile/settings page");
        } else {
          account.avatar_uploaded = false;
          account.avatar_reason = "skipped: session not active (" + account.status + ")";
        }
        try { await context.storageState({ path: path.join(SOCIAL_OUT, "sessions", persona.platform + ".json") }); } catch {}
      } catch (e) {
        account.status = "blocked_other";
        account.reason = String(e.message || e).slice(0, 220);
        if (page) await screenshot(page, `${persona.platform}-error`);
      } finally {
        try { if (context) await context.close(); } catch {}
      }
    } else {
      account.status = "blocked_other";
      account.reason = "playwright/chromium unavailable in job";
    }
    accounts.push(account);
    // public + private inventories updated incrementally after every platform (so partial results survive freeze)
    const pubNow = { generated_at: nowIso(), run_id: RUN_ID, campaign_id: campaignCfg.campaign_id, active_sessions: accounts.filter((a) => a.status === "active").length, accounts: accounts.map((a) => ({ ...a })) };
    writeJson(path.join(OUT, "accounts-public.json"), pubNow);
    writeJson(path.join(SOCIAL_OUT, "accounts-public.json"), pubNow);
    writeJson(path.join(SOCIAL_OUT, "accounts.json"), { generated_at: nowIso(), run_id: RUN_ID, accounts: accounts.map((a) => ({ ...a, password: (personas.find((p) => p.platform === a.platform) || {}).password || "", email_password: mailboxes[a.platform]?.password || "", email_provider: mailboxes[a.platform]?.provider || "" })) });
    shLog(`${persona.platform}: status=${account.status} otp=${account.otp_verified} avatar=${account.avatar_uploaded} reason=${account.reason}`);
  }
  // public inventory without passwords/secrets
  const publicAccounts = accounts.map((a) => ({ ...a }));
  const pub = { generated_at: nowIso(), run_id: RUN_ID, campaign_id: campaignCfg.campaign_id, active_sessions: accounts.filter((a) => a.status === "active").length, accounts: publicAccounts };
  writeJson(path.join(OUT, "accounts-public.json"), pub);
  writeJson(path.join(SOCIAL_OUT, "accounts-public.json"), pub);
  // private with passwords and mailbox creds
  const priv = { generated_at: nowIso(), run_id: RUN_ID, accounts: accounts.map((a) => ({ ...a, password: (personas.find((p) => p.platform === a.platform) || {}).password || "", email_password: mailboxes[a.platform]?.password || "", email_provider: mailboxes[a.platform]?.provider || "" })) };
  writeJson(path.join(SOCIAL_OUT, "accounts.json"), priv);
  shLog("social_accounts done: " + accounts.map((a) => a.platform + "=" + a.status).join(", "));
}

main().catch((e) => { console.error("FATAL", e); process.exitCode = 1; });
