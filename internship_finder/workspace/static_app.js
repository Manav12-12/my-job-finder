(() => {
  "use strict";

  const PAGE_SIZE = 12;
  const DEFAULT_SORT = "random";
  const STORAGE_KEYS = {
    resume: "internship_finder.v1.resume",
    saved: "internship_finder.v1.saved",
    applied: "internship_finder.v1.applied",
    dismissed: "internship_finder.v1.dismissed",
    savedListings: "internship_finder.v1.saved_listings",
  };

  const VIEWS = {
    "/": "All listings",
    "/jobs": "Jobs",
    "/internships": "Internships",
    "/remote": "Remote",
    "/paid-work": "Paid Work",
    "/saved": "Applied",
    "/sources": "Sources",
  };

  const INTERNSHIP_TYPES = new Set(["internship", "apprenticeship"]);
  const SPECIALIZED_CATEGORIES = new Set(["machine-learning", "cybersecurity"]);

  const EXPERIENCE_FILTER_OPTIONS = [
    "entry-level",
    "non-entry",
    "mid-level",
    "senior",
    "phd",
    "unspecified",
  ];

  const PAY_FILTER_OPTIONS = ["paid", "unpaid", "unspecified"];
  const POSTED_FILTER_OPTIONS = ["24h", "3d", "7d", "14d", "30d"];
  const POSTED_WINDOW_MS = {
    "24h": 24 * 60 * 60 * 1000,
    "3d": 3 * 24 * 60 * 60 * 1000,
    "7d": 7 * 24 * 60 * 60 * 1000,
    "14d": 14 * 24 * 60 * 60 * 1000,
    "30d": 30 * 24 * 60 * 60 * 1000,
  };
  const NEW_BADGE_WINDOW_MS = 3 * 86400 * 1000;
  const FUTURE_SKEW_MS = 3600 * 1000;

  const SORT_OPTIONS = [
    ["random", "Random order"],
    ["newest", "Latest first"],
    ["oldest", "Oldest first"],
    ["source", "Source (A-Z)"],
    ["source-desc", "Source (Z-A)"],
    ["pay-desc", "Pay (highest first)"],
    ["experience", "Experience (entry level first)"],
    ["experience-desc", "Experience (senior first)"],
  ];

  const SORT_LABELS = Object.fromEntries(SORT_OPTIONS);

  const EXPERIENCE_ASC = {
    "entry-level": 0,
    "mid-level": 1,
    phd: 2,
    senior: 3,
    unspecified: 4,
  };
  const EXPERIENCE_DESC = {
    senior: 0,
    phd: 1,
    "mid-level": 2,
    "entry-level": 3,
    unspecified: 4,
  };

  const FILTERS = [
    ["category", "Category"],
    ["eligibility", "Eligibility"],
    ["employment", "Employment"],
    ["source", "Source"],
    ["experience", "Experience level"],
    ["pay", "Pay"],
    ["applied", "Application status"],
    ["posted", "Posted"],
    ["freshness", "Listing status"],
  ];

  const SEARCH_ALIASES = {
    ai: ["ai", "artificial intelligence", "machine learning", "llm", "genai"],
    ml: ["ml", "machine learning", "deep learning", "ai/ml"],
    dl: ["dl", "deep learning", "neural"],
    nlp: ["nlp", "natural language processing", "llm"],
    cv: ["cv", "computer vision"],
    cyber: ["cyber", "cybersecurity", "infosec", "appsec", "devsecops", "security"],
    sec: ["sec", "security", "cybersecurity", "infosec", "appsec"],
    js: ["js", "javascript", "node.js", "nodejs", "react", "next.js"],
    ts: ["ts", "typescript"],
    py: ["py", "python", "django", "fastapi", "flask"],
    fe: ["fe", "frontend", "front-end", "react", "vue", "angular"],
    be: ["be", "backend", "back-end", "api"],
    fs: ["fs", "fullstack", "full-stack", "full stack"],
    fullstack: ["fullstack", "full-stack", "full stack"],
    frontend: ["frontend", "front-end", "front end"],
    backend: ["backend", "back-end", "back end"],
    swe: ["swe", "software engineer", "software engineering", "software developer"],
    sde: ["sde", "software engineer", "software developer"],
    k8s: ["k8s", "kubernetes"],
    node: ["node", "node.js", "nodejs"],
    react: ["react", "reactjs", "react.js", "next.js"],
    freelance: ["freelance", "freelancer", "contract", "contractor", "gig", "fixed price"],
    contract: ["contract", "contractor", "freelance", "freelancer"],
    intern: ["intern", "internship", "apprentice", "apprenticeship", "co-op"],
    wfh: ["wfh", "remote", "work from home", "distributed"],
  };

  const FIT_FIELDS = [
    ["required_matches", "Required skills found"],
    ["required_gaps", "Required skills missing"],
    ["preferred_matches", "Preferred skills found"],
    ["preferred_gaps", "Preferred skills missing"],
    ["unknowns", "Uncertain criteria"],
  ];

  const FIT_ALIASES = {
    "amazon web services": "aws",
    "google cloud platform": "gcp",
    js: "javascript",
    ts: "typescript",
    nodejs: "node.js",
    "node js": "node.js",
    reactjs: "react",
    "react.js": "react",
    postgres: "postgresql",
    k8s: "kubernetes",
    "c sharp": "c#",
    "c plus plus": "c++",
    "structured query language": "sql",
    cs: "computer science",
  };

  const FIT_SECTION_RE =
    /^(?:(?<required>required(?: skills| qualifications)?|requirements|minimum(?: requirements| qualifications)|must have)|(?<preferred>preferred(?: skills| qualifications)?|desired (?:skills|qualifications)|nice to have|bonus(?: skills)?))/i;
  const FIT_INLINE_RE = /^(?<item>.+?)\s+(?:(?:is|are)\s+)?(?<priority>required|preferred|a plus|nice to have)$/i;
  const FIT_REQUIRED_PREFIX_RE = /^(?:must have|we require)\s+/i;
  const FIT_LIST_ITEM_RE = /^(?:[-*•]\s+|\d+[.)]\s+)/;
  const FIT_SKILL_RE = /^\.?[\w][\w.+#-]*(?:\s+\.?[\w][\w.+#-]*){0,3}$/;
  const FIT_SKILL_PREFIX_RE =
    /^(?:(?:proficiency|familiarity)\s+(?:in|with)|(?:working )?knowledge of|experience (?:in|with|using))\s+/i;
  const FIT_AMBIGUOUS_RE = /\b(?:or|either|equivalent|similar)\b|[/()]/i;
  const FIT_QUALIFIER_RE =
    /\b(?:and|some|any|optional|years?|months?|must|should|have|has|is|are|without|no|not|familiar(?:ity)?|knowledge|experience|proficien\w*|ability|degree|certification|eligible|eligibility|currently|enrolled|required|preferred|a plus|nice to have|basic|advanced|strong|at least|if)\b/i;
  const FIT_UNCERTAIN_RESUME_RE =
    /\b(?:no|not|never|without|lack(?:s|ing)?|learning|beginner|beginning|limited|planned|planning|interested|interest|exposure|pursuing|aspiring|exploring|in progress|to learn|expected|candidate|incomplete|coursework toward)\b/i;
  const FIT_NON_QUAL_RE =
    /^(?:about(?: us| the role)?|responsibilities|benefits|compensation|location|how to apply)\s*(?::|$)/i;
  const FIT_DURATION_RE =
    /^(?:(?:at least|minimum(?: of)?)\s+)?(?<count>\d+(?:\.\d+)?)(?<plus>\+)?\s*(?:-\s*)?(?<unit>years?|months?)(?:['’])?(?:\s+of)?\s+(?:(?<before>.+?)\s+experience|experience(?:\s+(?:in|with|using)\s+(?<after>.+))?)$/i;
  const FIT_DEGREE_NAMES = {
    bachelor: "bachelor(?:['’]s|s)?(?: of (?:science|arts|engineering))?|b\\.?s\\.?|b\\.?sc\\.?|b\\.?a\\.?|b\\.?eng\\.?",
    master: "master(?:['’]s|s)?(?: of (?:science|arts|engineering))?|m\\.?s\\.?|m\\.?sc\\.?|m\\.?a\\.?|m\\.?eng\\.?",
    doctorate: "doctorate|doctoral|ph\\.?d\\.?",
    associate: "associate(?:['’]s|s)?",
  };
  const FIT_DEGREE_RE = new RegExp(
    `^(?:(?:earned|completed|hold|holds)\\s+(?:an?\\s+)?)?(?<level>${Object.entries(FIT_DEGREE_NAMES)
      .map(([lvl, pat]) => `(?<${lvl}>${pat})`)
      .join("|")})(?:\\s+degree)?(?:\\s+in\\s+(?<field>.+))?$`,
    "i"
  );

  // Runtime state
  let catalogJobs = [];
  let sourcesData = null;
  let visibleCount = PAGE_SIZE;
  let activeSeed = "";
  let selectedUrl = "";
  let toastTimer = null;

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function escapeRegex(value) {
    return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function safeHttpUrl(value) {
    if (typeof value !== "string" || !value.trim()) return "";
    try {
      const parsed = new URL(value);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch {
      return "";
    }
    return "";
  }

  function generateSeed() {
    if (typeof crypto !== "undefined" && crypto.getRandomValues) {
      const bytes = new Uint8Array(6);
      crypto.getRandomValues(bytes);
      return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    }
    return Math.random().toString(16).slice(2, 14).padEnd(12, "0");
  }

  function fnv1aHex(input) {
    let h1 = 0x811c9dc5;
    let h2 = 0x9e3779b9;
    for (let i = 0; i < input.length; i += 1) {
      const code = input.charCodeAt(i);
      h1 ^= code;
      h1 = Math.imul(h1, 0x01000193);
      h2 ^= code + i;
      h2 = Math.imul(h2, 0x85ebca6b);
    }
    return (h1 >>> 0).toString(16).padStart(8, "0") + (h2 >>> 0).toString(16).padStart(8, "0");
  }

  const LOC_INDIA_RE = /\b(?:india|bengaluru|bangalore|hyderabad|pune|mumbai|delhi|gurugram|gurgaon|chennai|noida|kolkata)\b/i;
  const LOC_REMOTE_RE = /\b(?:remote|world[\s-]?wide|anywhere|global|distributed|wfh)\b/i;

  function compactLocation(location, eligibility = "", maxItems = 3) {
    const text = typeof location === "string" ? location.trim() : "";
    if (!text) return "";
    let rawParts = text.split(";").map((p) => p.trim()).filter(Boolean);
    if (rawParts.length === 1 && text.length > 140 && (text.match(/,/g) || []).length >= 6) {
      rawParts = text.split(",").map((p) => p.trim()).filter(Boolean);
    }
    const seen = new Set();
    const parts = [];
    for (const part of rawParts) {
      const key = part.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        parts.push(part);
      }
    }
    const joined = parts.join("; ");
    if (parts.length <= maxItems && joined.length <= 120) return joined;

    const hasIndia = parts.some((p) => LOC_INDIA_RE.test(p));
    const hasRemote = eligibility === "worldwide" || parts.some((p) => LOC_REMOTE_RE.test(p));
    if (parts.length >= 12) {
      if (hasRemote) return hasIndia ? "Worldwide remote (incl. India)" : "Worldwide remote";
      if (hasIndia) return `India (+${parts.length - 1} other regions)`;
      return `${parts[0].slice(0, 45)} (+${parts.length - 1} more)`;
    }
    const priority = (p) => (LOC_INDIA_RE.test(p) ? 0 : LOC_REMOTE_RE.test(p) ? 1 : 2);
    const ordered = parts.slice().sort((a, b) => priority(a) - priority(b));
    const shown = ordered.slice(0, maxItems).map((p) => (p.length <= 50 ? p : `${p.slice(0, 47).trimEnd()}...`));
    const extra = parts.length - shown.length;
    return extra > 0 ? `${shown.join("; ")} (+${extra} more)` : shown.join("; ");
  }

  function optionLabel(value) {
    const map = {
      "machine-learning": "AI / Machine learning",
      software: "Software / Web dev",
      "bengaluru-hybrid": "Bengaluru hybrid",
      "non-entry": "Not entry level",
      phd: "PhD / Doctoral",
      "24h": "Last 24 hours",
      "3d": "Last 3 days",
      "7d": "Last 7 days",
      "14d": "Last 14 days",
      "30d": "Last 30 days",
    };
    if (map[value]) return map[value];
    const clean = String(value || "").replace(/-/g, " ");
    return clean ? clean[0].toUpperCase() + clean.slice(1) : "";
  }

  function filterOptionLabel(key, value) {
    return key === "source" ? value : optionLabel(value);
  }

  function employmentGroup(value) {
    return INTERNSHIP_TYPES.has(value) ? "internship" : value || "";
  }

  // Browser localStorage persistence
  function getStorage() {
    try {
      if (typeof window !== "undefined" && window.localStorage) return window.localStorage;
      if (typeof globalThis !== "undefined" && globalThis.localStorage) return globalThis.localStorage;
    } catch {
      return null;
    }
    return null;
  }

  function readJsonStorage(key, fallback) {
    try {
      const storage = getStorage();
      if (!storage) return fallback;
      const raw = storage.getItem(key);
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      return parsed ?? fallback;
    } catch {
      return fallback;
    }
  }

  function writeJsonStorage(key, value) {
    try {
      const storage = getStorage();
      if (!storage) return false;
      storage.setItem(key, JSON.stringify(value));
      return true;
    } catch {
      return false;
    }
  }

  function getResume() {
    try {
      const storage = getStorage();
      return storage ? storage.getItem(STORAGE_KEYS.resume) || "" : "";
    } catch {
      return "";
    }
  }

  function setResume(text) {
    try {
      const storage = getStorage();
      if (!storage) return false;
      storage.setItem(STORAGE_KEYS.resume, String(text || ""));
      return true;
    } catch {
      return false;
    }
  }

  function getSavedSet() {
    const items = readJsonStorage(STORAGE_KEYS.saved, []);
    return new Set(Array.isArray(items) ? items.filter((u) => typeof u === "string") : []);
  }

  function getAppliedSet() {
    const items = readJsonStorage(STORAGE_KEYS.applied, []);
    return new Set(Array.isArray(items) ? items.filter((u) => typeof u === "string") : []);
  }

  function getDismissedSet() {
    const items = readJsonStorage(STORAGE_KEYS.dismissed, []);
    return new Set(Array.isArray(items) ? items.filter((u) => typeof u === "string") : []);
  }

  function getSavedSnapshots() {
    const obj = readJsonStorage(STORAGE_KEYS.savedListings, {});
    return obj && typeof obj === "object" && !Array.isArray(obj) ? obj : {};
  }

  function cleanJobSnapshot(job) {
    const copy = { ...job };
    delete copy._haystack;
    return copy;
  }

  function setSavedState(job, saved) {
    const savedSet = getSavedSet();
    const appliedSet = getAppliedSet();
    const snapshots = getSavedSnapshots();
    if (saved) {
      savedSet.add(job.url);
      snapshots[job.url] = cleanJobSnapshot(job);
    } else {
      savedSet.delete(job.url);
      if (!appliedSet.has(job.url)) {
        delete snapshots[job.url];
      }
    }
    writeJsonStorage(STORAGE_KEYS.saved, Array.from(savedSet).sort());
    writeJsonStorage(STORAGE_KEYS.savedListings, snapshots);
    return { saved: savedSet.has(job.url), applied: appliedSet.has(job.url) };
  }

  function setAppliedState(job, applied) {
    const appliedSet = getAppliedSet();
    const savedSet = getSavedSet();
    const snapshots = getSavedSnapshots();
    if (applied) {
      appliedSet.add(job.url);
      savedSet.add(job.url);
      snapshots[job.url] = cleanJobSnapshot(job);
      writeJsonStorage(STORAGE_KEYS.saved, Array.from(savedSet).sort());
      writeJsonStorage(STORAGE_KEYS.savedListings, snapshots);
    } else {
      appliedSet.delete(job.url);
    }
    writeJsonStorage(STORAGE_KEYS.applied, Array.from(appliedSet).sort());
    return { saved: savedSet.has(job.url), applied: appliedSet.has(job.url) };
  }

  function setDismissedState(job, dismissed) {
    const url = typeof job === "string" ? job : job?.url;
    if (!url) return { saved: false, applied: false, dismissed: false };
    const dismissedSet = getDismissedSet();
    if (dismissed) {
      dismissedSet.add(url);
    } else {
      dismissedSet.delete(url);
    }
    writeJsonStorage(STORAGE_KEYS.dismissed, Array.from(dismissedSet).sort());
    return {
      saved: getSavedSet().has(url),
      applied: getAppliedSet().has(url),
      dismissed: dismissedSet.has(url),
    };
  }

  function buildBackupPayload() {
    const savedSet = getSavedSet();
    const appliedSet = getAppliedSet();
    const dismissedSet = getDismissedSet();
    const snapshots = getSavedSnapshots();
    const byUrl = new Map(catalogJobs.map((j) => [j.url, j]));
    const savedListings = {};
    const snapshotUrls = new Set([...savedSet, ...appliedSet]);
    for (const url of snapshotUrls) {
      const sourceJob = byUrl.get(url) || snapshots[url];
      savedListings[url] = sourceJob ? cleanJobSnapshot(sourceJob) : { url, title: url, sources: [] };
    }
    return {
      version: 1,
      exported_at: new Date().toISOString(),
      resume: getResume(),
      saved: Array.from(savedSet).sort(),
      applied: Array.from(appliedSet).sort(),
      dismissed: Array.from(dismissedSet).sort(),
      saved_listings: savedListings,
    };
  }

  function importBackupPayload(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      throw new Error("Backup file must be a JSON object.");
    }
    if (typeof raw.resume === "string") {
      setResume(raw.resume);
    }
    const saved = Array.isArray(raw.saved) ? raw.saved.filter((u) => typeof u === "string" && safeHttpUrl(u)) : [];
    const applied = Array.isArray(raw.applied)
      ? raw.applied.filter((u) => typeof u === "string" && safeHttpUrl(u))
      : [];
    const dismissed = Array.isArray(raw.dismissed)
      ? raw.dismissed.filter((u) => typeof u === "string" && safeHttpUrl(u))
      : [];
    const savedSet = new Set([...getSavedSet(), ...saved, ...applied]);
    const appliedSet = new Set([...getAppliedSet(), ...applied]);
    const dismissedSet = new Set([...getDismissedSet(), ...dismissed]);
    const snapshots = { ...getSavedSnapshots() };
    if (raw.saved_listings && typeof raw.saved_listings === "object" && !Array.isArray(raw.saved_listings)) {
      for (const [url, item] of Object.entries(raw.saved_listings)) {
        if (safeHttpUrl(url) && item && typeof item === "object") {
          snapshots[url] = { ...item, url };
        }
      }
    }
    writeJsonStorage(STORAGE_KEYS.saved, Array.from(savedSet).sort());
    writeJsonStorage(STORAGE_KEYS.applied, Array.from(appliedSet).sort());
    writeJsonStorage(STORAGE_KEYS.dismissed, Array.from(dismissedSet).sort());
    writeJsonStorage(STORAGE_KEYS.savedListings, snapshots);
    return { saved: savedSet.size, applied: appliedSet.size, dismissed: dismissedSet.size };
  }

  // Client-side fit assessment (mirrors internship_finder/fit.py)
  function fitNormalize(text) {
    return String(text || "")
      .normalize("NFKC")
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean)
      .join(" ");
  }

  function fitCriteria(description) {
    let section = null;
    let ignored = false;
    const out = [];
    for (const rawLine of String(description || "").split(/\r?\n/)) {
      let line = fitNormalize(rawLine).replace(FIT_LIST_ITEM_RE, "");
      if (!line) continue;

      const heading = FIT_SECTION_RE.exec(line);
      if (heading && ["", ":"].includes(line.slice(heading[0].length).trim().slice(0, 1))) {
        section = heading.groups.required ? "required" : "preferred";
        ignored = false;
        line = line.slice(heading[0].length).trim().replace(/^:/, "").trim();
      } else if (FIT_NON_QUAL_RE.test(line)) {
        ignored = true;
        continue;
      } else if (line.endsWith(":")) {
        section = null;
        ignored = false;
        out.push([null, line.slice(0, -1).trim()]);
        continue;
      }

      if (!line || ignored) continue;
      line = line.replace(/\.+$/, "");
      if (FIT_AMBIGUOUS_RE.test(line)) {
        out.push([section, line]);
        continue;
      }
      for (const rawItem of line.split(/[,;]/)) {
        const item = rawItem.trim();
        if (!item) continue;
        const inline = FIT_INLINE_RE.exec(item);
        if (inline) {
          const priority = inline.groups.priority === "required" ? "required" : "preferred";
          out.push([priority, inline.groups.item]);
        } else if (FIT_REQUIRED_PREFIX_RE.test(item)) {
          out.push(["required", item.replace(FIT_REQUIRED_PREFIX_RE, "")]);
        } else {
          out.push([section, item]);
        }
      }
    }
    return out;
  }

  function fitParseCriterion(item) {
    if (FIT_AMBIGUOUS_RE.test(item)) return null;
    const duration = FIT_DURATION_RE.exec(item);
    if (duration) {
      const subject = (duration.groups.before || duration.groups.after || "").trim();
      if (subject && (!FIT_SKILL_RE.test(subject) || FIT_QUALIFIER_RE.test(subject))) {
        return null;
      }
      let months = Number.parseFloat(duration.groups.count);
      if (duration.groups.unit.startsWith("year")) months *= 12;
      return {
        kind: "experience",
        subject: FIT_ALIASES[subject] || subject,
        minimum: months,
        field: null,
      };
    }

    const degree = FIT_DEGREE_RE.exec(item);
    if (degree) {
      const level = Object.keys(FIT_DEGREE_NAMES).find((k) => Boolean(degree.groups[k]));
      const field = degree.groups.field ? degree.groups.field.trim() : null;
      if (field && (!FIT_SKILL_RE.test(field) || FIT_QUALIFIER_RE.test(field))) {
        return null;
      }
      return {
        kind: "degree",
        subject: level,
        minimum: null,
        field: field ? FIT_ALIASES[field] || field : null,
      };
    }

    const skill = item.replace(FIT_SKILL_PREFIX_RE, "");
    if (FIT_SKILL_RE.test(skill) && !FIT_QUALIFIER_RE.test(skill)) {
      return {
        kind: "skill",
        subject: FIT_ALIASES[skill] || skill,
        minimum: null,
        field: null,
      };
    }
    return null;
  }

  function fitSubjectPattern(subject) {
    const names = [subject];
    for (const [alias, canonical] of Object.entries(FIT_ALIASES)) {
      if (canonical === subject) names.push(alias);
    }
    if (subject === "sql") names.push("postgresql", "postgres");
    const terms = names.map(escapeRegex).join("|");
    return new RegExp(`(?<![\\w.+#-])(?:${terms})(?![\\w+#-]|\\.\\w)`, "i");
  }

  function fitResumeClauses(resume) {
    const chunks = String(resume || "").split(/\n+|;|(?<=[!?])\s+|(?<!\b\w\.)(?<=\.)\s+/);
    const clauses = [];
    for (const chunk of chunks) {
      const original = chunk.trim();
      if (!original) continue;
      const normalized = fitNormalize(original).replace(FIT_LIST_ITEM_RE, "").replace(/\.+$/, "");
      clauses.push([original, normalized, FIT_UNCERTAIN_RESUME_RE.test(normalized)]);
    }
    return clauses;
  }

  function assessFit(resume, description) {
    const buckets = { required: [[], []], preferred: [[], []] };
    const evidence = {};
    const uncertainty = {};
    const clauses = fitResumeClauses(resume);
    const seenPairs = new Set();
    const criteria = [];
    for (const [section, item] of fitCriteria(description)) {
      const pairKey = `${section || ""}::${item}`;
      if (seenPairs.has(pairKey)) continue;
      seenPairs.add(pairKey);
      criteria.push([section, item, section ? fitParseCriterion(item) : null]);
    }
    const criterionKey = (c) => `${c.kind}|${c.subject}|${c.minimum}|${c.field}`;
    const requiredKeys = new Set(
      criteria.filter(([sec, , c]) => sec === "required" && c).map(([, , c]) => criterionKey(c))
    );
    const seen = new Set();

    for (const [section, item, criterion] of criteria) {
      if (!criterion) {
        uncertainty[item] = "Role wording does not specify a supported, unambiguous criterion.";
        continue;
      }
      const key = criterionKey(criterion);
      if (section === "preferred" && requiredKeys.has(key)) continue;
      const secKey = `${section}::${key}`;
      if (seen.has(secKey)) continue;
      seen.add(secKey);

      if (!clauses.length) {
        uncertainty[item] = "Resume text is empty.";
        continue;
      }

      let matched = false;
      let excerpts = [];
      let reason = null;
      if (criterion.kind === "skill") {
        const pattern = fitSubjectPattern(criterion.subject);
        const mentions = clauses.filter(([, line]) => pattern.test(line));
        const strong = mentions.filter(([, , unc]) => !unc).map(([orig]) => orig);
        if (strong.length) {
          matched = true;
          excerpts = strong;
        } else if (mentions.length) {
          reason = "Resume mentions the skill with qualifying or negative wording.";
        }
      } else {
        const positive = [];
        const lower = [];
        let uncertainDuration = false;
        const subjectPattern = criterion.subject ? fitSubjectPattern(criterion.subject) : null;
        for (const [original, line, unc] of clauses) {
          if (unc) {
            if (criterion.kind === "experience" && (!subjectPattern || subjectPattern.test(line))) {
              uncertainDuration = true;
            }
            continue;
          }
          const claim = fitParseCriterion(line);
          if (!claim || claim.kind !== criterion.kind) continue;
          if (criterion.kind === "degree") {
            if (claim.subject === criterion.subject && (!criterion.field || claim.field === criterion.field)) {
              positive.push(original);
            }
          } else if (claim.subject === criterion.subject) {
            if (claim.minimum >= criterion.minimum) {
              positive.push(original);
            } else {
              const durMatch = FIT_DURATION_RE.exec(line);
              if (durMatch?.groups?.plus || line.startsWith("at least ") || line.startsWith("minimum ")) {
                uncertainDuration = true;
              } else {
                lower.push(original);
              }
            }
          }
        }
        if (positive.length) {
          matched = true;
          excerpts = positive;
        } else if (lower.length && !uncertainDuration) {
          matched = false;
          excerpts = lower;
        } else if (criterion.kind === "degree") {
          reason = "Resume does not establish a completed degree at the stated level and field.";
        } else {
          reason = "Resume does not establish a duration for the stated experience.";
        }
      }

      if (reason) {
        uncertainty[item] = reason;
        continue;
      }
      const [matches, gaps] = buckets[section];
      (matched ? matches : gaps).push(item);
      if (excerpts.length) {
        evidence[item] = Array.from(new Set(excerpts));
      }
    }

    const [required_matches, required_gaps] = buckets.required;
    const [preferred_matches, preferred_gaps] = buckets.preferred;
    const matchedCount = required_matches.length + preferred_matches.length;
    const assessedCount = matchedCount + required_gaps.length + preferred_gaps.length;
    return {
      required_matches,
      required_gaps,
      preferred_matches,
      preferred_gaps,
      unknowns: Object.keys(uncertainty),
      score: assessedCount ? matchedCount / assessedCount : null,
      evidence,
      uncertainty,
    };
  }

  // Refined search (mirrors internship_finder/web.py)
  function parseSearchQuery(search) {
    const groups = [];
    let current = [];
    const excluded = [];
    const regex = /(-?)"([^"]+)"|(\S+)/g;
    let match;
    while ((match = regex.exec(String(search || ""))) !== null) {
      const [, negQuote, quoted, bare] = match;
      if (quoted !== undefined) {
        const term = quoted.toLowerCase().trim();
        if (!term) continue;
        if (negQuote) excluded.push(term);
        else current.push(term);
        continue;
      }
      if (bare === "OR" && current.length) {
        groups.push(current);
        current = [];
        continue;
      }
      const term = bare.toLowerCase();
      if (term.startsWith("-") && term.length > 1) {
        excluded.push(term.slice(1));
      } else if (term) {
        current.push(term);
      }
    }
    if (current.length) groups.push(current);
    return { groups, excluded };
  }

  function searchHaystack(job) {
    if (typeof job._haystack === "string") return job._haystack;
    const pay = job.pay || {};
    const parts = [
      job.title,
      job.company,
      job.location,
      job.description,
      job.category,
      job.eligibility,
      job.employment,
      (job.sources || []).join(" "),
      job.category ? optionLabel(job.category) : "",
      job.experience && job.experience !== "unspecified" ? optionLabel(job.experience) : "",
      pay.label || "",
      pay.status && pay.status !== "unspecified" ? pay.status : "",
    ];
    const haystack = parts.filter(Boolean).join(" ").toLowerCase();
    job._haystack = haystack;
    return haystack;
  }

  function termMatches(term, haystack) {
    const variants = SEARCH_ALIASES[term];
    if (variants) {
      return variants.some((alias) => {
        if (alias.length <= 2) {
          return new RegExp(`\\b${escapeRegex(alias)}\\b`, "i").test(haystack);
        }
        return haystack.includes(alias);
      });
    }
    return haystack.includes(term);
  }

  function matchesSearch(job, parsed) {
    if (!parsed.groups.length && !parsed.excluded.length) return true;
    const haystack = searchHaystack(job);
    if (parsed.excluded.some((term) => termMatches(term, haystack))) return false;
    if (!parsed.groups.length) return true;
    return parsed.groups.some((group) => group.every((term) => termMatches(term, haystack)));
  }

  // Source-diversified random and deterministic sorting (mirrors internship_finder/classify.py)
  function primarySource(job) {
    const sources = (job.sources || []).map((s) => String(s).trim().toLowerCase()).filter(Boolean).sort();
    if (sources.length) return sources[0];
    return String(job.company || "").trim().toLowerCase();
  }

  function sourceKey(job) {
    return (job.sources || []).map((s) => String(s).trim().toLowerCase()).filter(Boolean).sort().join(", ");
  }

  function compareFreshnessAsc(a, b) {
    const ta = a.pub_tier ?? 3;
    const tb = b.pub_tier ?? 3;
    if (ta !== tb) return ta - tb;
    const ma = ta < 3 ? -(a.pub_ms || 0) : 0;
    const mb = tb < 3 ? -(b.pub_ms || 0) : 0;
    if (ma !== mb) return ma - mb;
    return a.url.localeCompare(b.url);
  }

  function sortJobs(jobs, sortMode, seed) {
    if (sortMode === "random") {
      const buckets = new Map();
      for (const job of jobs) {
        const key = primarySource(job);
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push([fnv1aHex(`${seed}:${job.url}`), job.url, job]);
      }
      const ranked = [];
      for (const items of buckets.values()) {
        items.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1].localeCompare(b[1])));
        items.forEach(([, url, job], roundIdx) => {
          const token = `${String(roundIdx).padStart(6, "0")}:${fnv1aHex(`${seed}:r:${roundIdx}:${url}`)}`;
          ranked.push([token, url, job]);
        });
      }
      ranked.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1].localeCompare(b[1])));
      return ranked.map((row) => row[2]);
    }

    const list = jobs.slice();
    list.sort((a, b) => {
      if (sortMode === "newest") {
        const ta = 3 - (a.pub_tier ?? 3);
        const tb = 3 - (b.pub_tier ?? 3);
        if (ta !== tb) return tb - ta;
        if ((a.pub_ms || 0) !== (b.pub_ms || 0)) return (b.pub_ms || 0) - (a.pub_ms || 0);
        return b.url.localeCompare(a.url);
      }
      if (sortMode === "oldest") {
        const ta = a.pub_tier ?? 3;
        const tb = b.pub_tier ?? 3;
        if (ta !== tb) return ta - tb;
        if ((a.pub_ms || 0) !== (b.pub_ms || 0)) return (a.pub_ms || 0) - (b.pub_ms || 0);
        return a.url.localeCompare(b.url);
      }
      if (sortMode === "source") {
        const sa = sourceKey(a);
        const sb = sourceKey(b);
        if (Boolean(sa) !== Boolean(sb)) return sa ? -1 : 1;
        if (sa !== sb) return sa.localeCompare(sb);
        return compareFreshnessAsc(a, b);
      }
      if (sortMode === "source-desc") {
        const sa = sourceKey(a);
        const sb = sourceKey(b);
        if (sa !== sb) return sb.localeCompare(sa);
        const ta = 3 - (a.pub_tier ?? 3);
        const tb = 3 - (b.pub_tier ?? 3);
        if (ta !== tb) return tb - ta;
        if ((a.pub_ms || 0) !== (b.pub_ms || 0)) return (b.pub_ms || 0) - (a.pub_ms || 0);
        return b.url.localeCompare(a.url);
      }
      if (sortMode === "pay-desc") {
        const rankOf = (j) => {
          const p = j.pay || {};
          if (p.status === "paid" && typeof p.amount === "number") return [0, -p.amount];
          if (p.status === "paid") return [1, 0];
          if (p.status === "unspecified" || !p.status) return [2, 0];
          return [3, 0];
        };
        const [ra, aa] = rankOf(a);
        const [rb, ab] = rankOf(b);
        if (ra !== rb) return ra - rb;
        if (aa !== ab) return aa - ab;
        return compareFreshnessAsc(a, b);
      }
      if (sortMode === "experience" || sortMode === "experience-desc") {
        const order = sortMode === "experience" ? EXPERIENCE_ASC : EXPERIENCE_DESC;
        const ra = order[a.experience || "unspecified"] ?? 4;
        const rb = order[b.experience || "unspecified"] ?? 4;
        if (ra !== rb) return ra - rb;
        return compareFreshnessAsc(a, b);
      }
      return 0;
    });
    return list;
  }

  // Formatting helpers
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function formatUtcDate(iso, hasTz = true) {
    if (!iso) return "Unknown";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "Unknown";
    const dd = String(date.getUTCDate()).padStart(2, "0");
    const mon = MONTHS[date.getUTCMonth()];
    const yyyy = date.getUTCFullYear();
    const hh = String(date.getUTCHours()).padStart(2, "0");
    const mm = String(date.getUTCMinutes()).padStart(2, "0");
    const zone = hasTz ? " UTC" : " (time zone unspecified)";
    return `<time datetime="${escapeHtml(iso)}">${dd} ${mon} ${yyyy}, ${hh}:${mm}${zone}</time>`;
  }

  function formatEpoch(seconds) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "Never";
    return formatUtcDate(new Date(seconds * 1000).toISOString(), true);
  }

  function currentListingState(job, nowSec) {
    if (typeof job.expires_at === "number" && job.expires_at <= nowSec) return "expired";
    return job.stale ? "stale" : "current";
  }

  function matchesPosted(job, selected, nowSec = Date.now() / 1000) {
    if (!selected) return true;
    const windowMs = POSTED_WINDOW_MS[selected];
    if (!windowMs) return false;
    if (!job || typeof job !== "object") return false;
    const tier = typeof job.pub_tier === "number" ? job.pub_tier : 3;
    const pubMs = typeof job.pub_ms === "number" && Number.isFinite(job.pub_ms) ? job.pub_ms : 0;
    if (tier >= 3 || pubMs <= 0) return false;
    const effectiveNow = typeof nowSec === "number" && Number.isFinite(nowSec) ? nowSec : Date.now() / 1000;
    const ageMs = effectiveNow * 1000 - pubMs;
    return ageMs >= -FUTURE_SKEW_MS && ageMs <= windowMs;
  }

  function isFreshListing(job, nowSec = Date.now() / 1000) {
    if (!job || job.pub_tier !== 0) return false;
    const pubMs = typeof job.pub_ms === "number" && Number.isFinite(job.pub_ms) ? job.pub_ms : 0;
    if (pubMs <= 0) return false;
    const effectiveNow = typeof nowSec === "number" && Number.isFinite(nowSec) ? nowSec : Date.now() / 1000;
    const ageMs = effectiveNow * 1000 - pubMs;
    return ageMs >= -FUTURE_SKEW_MS && ageMs <= NEW_BADGE_WINDOW_MS;
  }

  // Routing via URL hash (#/path?query)
  function parseRoute(rawHash) {
    const source = typeof rawHash === "string" ? rawHash : (window.location.hash || "#/");
    const raw = source.replace(/^#/, "");
    const [rawPath, rawQuery = ""] = raw.split("?");
    let path = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;
    if (path === "/apprenticeships") path = "/internships";
    if (path === "/applied") path = "/saved";
    if (!Object.prototype.hasOwnProperty.call(VIEWS, path)) path = "/";
    const params = new URLSearchParams(rawQuery);
    return { path, params };
  }

  function buildHash(path, params) {
    const clean = new URLSearchParams();
    for (const [key, value] of params.entries()) {
      if (!value) continue;
      if (key === "sort" && value === DEFAULT_SORT) continue;
      clean.set(key, value);
    }
    const qs = clean.toString();
    return `#${path}${qs ? `?${qs}` : ""}`;
  }

  function navigateTo(hash, { replace = false } = {}) {
    if (replace) {
      window.history.replaceState(null, "", hash);
      render();
    } else if (window.location.hash === hash) {
      render();
    } else {
      window.location.hash = hash;
    }
  }

  function showToast(message, variant = "neutral", { undoLabel = "", onUndo = null, durationMs = null } = {}) {
    if (!message || !document.body) return;
    let toast = document.querySelector("#workspace-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "workspace-toast";
      toast.setAttribute("aria-live", "polite");
      toast.setAttribute("aria-atomic", "true");
      document.body.append(toast);
    }
    toast.dataset.variant = variant;
    toast.replaceChildren();

    const msgSpan = document.createElement("span");
    msgSpan.className = "toast-message";
    msgSpan.textContent = message;
    toast.append(msgSpan);

    const hasUndo = typeof onUndo === "function";
    if (hasUndo) {
      const undoBtn = document.createElement("button");
      undoBtn.type = "button";
      undoBtn.className = "toast-undo";
      undoBtn.textContent = undoLabel || "Undo";
      undoBtn.addEventListener("click", () => {
        if (toastTimer !== null) {
          clearTimeout(toastTimer);
          toastTimer = null;
        }
        toast.classList.remove("is-visible");
        toast.classList.remove("has-action");
        onUndo();
      });
      toast.append(undoBtn);
    }

    toast.classList.toggle("has-action", hasUndo);
    toast.classList.add("is-visible");
    if (toastTimer !== null) clearTimeout(toastTimer);
    const timeout = typeof durationMs === "number" && durationMs > 0 ? durationMs : hasUndo ? 6000 : 3500;
    toastTimer = window.setTimeout(() => {
      toast.classList.remove("is-visible");
      toast.classList.remove("has-action");
      toastTimer = null;
    }, timeout);
  }

  function selectCard(card) {
    if (!card) return;
    for (const other of document.querySelectorAll('.listing[data-selected="1"], .listing.is-selected')) {
      if (other === card) continue;
      delete other.dataset.selected;
      other.classList.remove("is-selected");
      other.querySelector(".selected-indicator")?.remove();
    }
    selectedUrl = card.dataset.url || "";
    card.dataset.selected = "1";
    card.classList.add("is-selected");
    const tags = card.querySelector(".tags");
    if (tags && !tags.querySelector(".selected-indicator")) {
      const indicator = document.createElement("span");
      indicator.className = "selected-indicator";
      indicator.textContent = "Selected";
      tags.append(indicator);
    }
  }

  function renderFitDetails(resume, description) {
    if (!resume.trim()) {
      return '<p class="fit-prompt"><a href="#resume" data-scroll-resume="1">Add resume text to assess fit</a></p>';
    }
    const result = assessFit(resume, description);
    const heading =
      result.score !== null ? `Fit details · ${Math.round(result.score * 100)}% matched` : "Fit details · Unknown";
    const items = FIT_FIELDS.map(([key, label]) => {
      const entries = (result[key] || []).map((item) => {
        const notes = result.evidence[item] || (result.uncertainty[item] ? [result.uncertainty[item]] : []);
        const detail = notes.map((n) => `<p class="evidence">${escapeHtml(n)}</p>`).join("");
        return `<li>${escapeHtml(item)}${detail}</li>`;
      });
      const val = entries.length ? `<ul>${entries.join("")}</ul>` : "None identified";
      return `<dt>${label}</dt><dd>${val}</dd>`;
    }).join("");
    return `<details class="fit"><summary>${escapeHtml(heading)}</summary><dl>${items}</dl></details>`;
  }

  function renderDescription(description) {
    const condensed = String(description || "").replace(/\s+/g, " ").trim();
    if (!condensed) return "";
    if (condensed.length <= 210) {
      return `<p class="description-preview">${escapeHtml(condensed)}</p>`;
    }
    let preview = condensed.slice(0, 210);
    const lastSpace = preview.lastIndexOf(" ");
    if (lastSpace > 40) preview = preview.slice(0, lastSpace);
    return (
      '<details class="description-disclosure">' +
      `<summary><span class="description-preview">${escapeHtml(preview)}…</span>` +
      '<span class="expand-description">Read full description</span>' +
      '<span class="collapse-description">Show less</span></summary>' +
      `<p class="description">${escapeHtml(description)}</p></details>`
    );
  }

  function renderListingCard(job, resume, savedSet, appliedSet, nowSec) {
    const isSaved = savedSet.has(job.url);
    const isApplied = appliedSet.has(job.url);
    const isSelected = selectedUrl === job.url;
    const url = safeHttpUrl(job.url);
    const applyHref = safeHttpUrl(job.apply_url) || url;
    const state = currentListingState(job, nowSec);
    const emp = optionLabel(employmentGroup(job.employment) || "job");
    const elig = optionLabel(job.eligibility || "uncertain");
    const cat = job.category ? optionLabel(job.category) : "";
    const exp = job.experience || "unspecified";
    const pay = job.pay || { status: "unspecified", label: "" };

    const tags = [];
    if (isFreshListing(job, nowSec)) {
      tags.push(["fresh-badge", "New"]);
    }
    tags.push(["type", emp]);
    if (cat) tags.push(["", cat]);
    if (exp !== "unspecified") {
      tags.push([exp === "phd" ? "experience phd" : "experience", optionLabel(exp)]);
    }
    if (pay.status !== "unspecified" && pay.label) {
      tags.push([pay.status === "paid" ? "pay" : "pay attention", pay.label]);
    }
    tags.push(["eligibility", `Eligibility: ${elig}`]);
    tags.push([state === "current" ? "current" : "attention", optionLabel(state)]);
    tags.push([isApplied ? "applied-status current" : "applied-status", isApplied ? "Applied" : "Not applied"]);
    if (isSaved) tags.push(["saved-status saved", "Saved"]);
    if (isSelected) tags.push(["selected-indicator", "Selected"]);

    const badges = tags.map(([cls, label]) => `<span class="${cls}">${escapeHtml(label)}</span>`).join("");
    const cleanLoc = compactLocation(job.location, job.eligibility);
    const metaLoc = cleanLoc ? ` · ${escapeHtml(cleanLoc)}` : "";
    const dateHtml = job.pub_iso ? formatUtcDate(job.pub_iso, job.pub_tz !== false) : "Unknown";
    const provenance = (job.sources || []).join(", ");

    return `
<article class="listing${isSelected ? " is-selected" : ""}" data-url="${escapeHtml(job.url)}" data-applied="${isApplied ? "1" : "0"}" data-saved="${isSaved ? "1" : "0"}"${isSelected ? ' data-selected="1"' : ""}>
  <div class="tags">${badges}</div>
  <h3 tabindex="-1"><a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(job.title)}</a></h3>
  <p class="meta">${escapeHtml(job.company || "")}${metaLoc}</p>
  <p class="meta">${escapeHtml(job.pub_kind || "Publication date")}: ${dateHtml}</p>
  ${renderDescription(job.description)}
  <div class="actions">
    <a class="button primary" href="${escapeHtml(applyHref)}" target="_blank" rel="noopener noreferrer">Apply on source</a>
    <button type="button" data-action="save" class="${isSaved ? "is-saved" : ""}" aria-pressed="${isSaved ? "true" : "false"}">${isSaved ? "Remove saved listing" : "Save listing"}</button>
    <button type="button" data-action="applied" class="${isApplied ? "is-applied" : ""}" aria-pressed="${isApplied ? "true" : "false"}">${isApplied ? "Undo applied" : "Mark applied"}</button>
    <button type="button" data-action="dismiss" class="remove-listing" aria-label="Remove listing">Remove</button>
  </div>
  ${renderFitDetails(resume, job.description)}
  <p class="meta provenance">Sources: ${escapeHtml(provenance)}</p>
</article>`;
  }

  function sourceCategory(source) {
    if (source?.status === "error") return "error";
    if (source?.status === "ok") {
      return typeof source.count === "number" && source.count > 0 ? "yielding" : "zero";
    }
    return "pending";
  }

  function sortSources(sources) {
    const rank = { error: 0, yielding: 1, zero: 2, pending: 3 };
    return sources.slice().sort((a, b) => {
      const ca = sourceCategory(a);
      const cb = sourceCategory(b);
      if (rank[ca] !== rank[cb]) return rank[ca] - rank[cb];
      if (ca === "yielding") {
        const diff = (b.count || 0) - (a.count || 0);
        if (diff !== 0) return diff;
      }
      return String(a?.source || "").localeCompare(String(b?.source || ""));
    });
  }

  function applySourcesFilter() {
    const section = document.querySelector("#sources");
    if (!section) return;
    const filterBar = section.querySelector(".sources-filter");
    const grid = section.querySelector(".source-grid");
    if (!filterBar || !grid) return;

    const searchInput = filterBar.querySelector("#source-search");
    const query = (searchInput?.value || "").trim().toLowerCase();
    const activeBtn = filterBar.querySelector("button.is-active, button[aria-pressed=\"true\"]");
    const activeFilter = (activeBtn?.dataset.sourceFilter || "all").toLowerCase();

    const cards = Array.from(grid.querySelectorAll(".source"));
    let visible = 0;
    for (const card of cards) {
      const state = (card.dataset.state || "").toLowerCase();
      const matchesStatus = activeFilter === "all" || state === activeFilter;
      let matchesQuery = true;
      if (query) {
        const name = card.dataset.source || card.querySelector("h3")?.textContent || "";
        const err = card.querySelector(".error")?.textContent || "";
        matchesQuery = `${name} ${err}`.toLowerCase().includes(query);
      }
      const show = matchesStatus && matchesQuery;
      card.hidden = !show;
      if (show) visible += 1;
    }

    const statusEl = section.querySelector("#sources-filter-status");
    if (statusEl) {
      statusEl.textContent = `Showing ${visible} of ${cards.length} sources`;
    }
    const emptyEl = section.querySelector(".sources-empty");
    if (emptyEl) {
      emptyEl.hidden = cards.length === 0 || visible > 0;
    }
  }

  function renderSourcesView(data) {
    const nowSec = Date.now() / 1000;
    const interval = data?.refresh_interval || 10 * 60 * 60;
    const hours = Math.max(1, Math.round(interval / 3600));
    const rawSources = Array.isArray(data?.sources) ? data.sources : [];
    const sources = sortSources(rawSources);
    const succeeded = sources.filter((s) => s.status === "ok").length;
    const yieldingCount = sources.filter((s) => s.status === "ok" && typeof s.count === "number" && s.count > 0).length;
    const outageCount = sources.filter((s) => s.status === "error").length;
    const zeroYieldCount = sources.filter((s) => s.status === "ok" && !(typeof s.count === "number" && s.count > 0)).length;
    const counts = data?.counts || { listings: catalogJobs.length, missing_dates: 0, multiple_sources: 0 };
    const refreshed = data?.last_refresh ? formatEpoch(data.last_refresh) : "Never";
    let nextDue = data?.next_due ? formatEpoch(data.next_due) : "Due now";
    if (typeof data?.next_due === "number" && data.next_due <= nowSec) {
      nextDue += " · Due";
    }
    const actionsUrl = safeHttpUrl(data?.actions_url);
    const refreshControl = actionsUrl
      ? `<a class="button" href="${escapeHtml(actionsUrl)}" target="_blank" rel="noopener noreferrer">Open GitHub Actions refresh</a>`
      : `<button type="button" id="reload-catalog-btn">Reload latest snapshot</button>`;

    const cards = sources
      .map((source) => {
        const statusMeta =
          {
            ok: ["Healthy", "current"],
            error: ["Source outage", "attention"],
            pending: ["Awaiting first refresh", ""],
          }[source.status] || ["Unknown", ""];
        const state = sourceCategory(source);
        let fresh = "Unknown";
        if (source.last_success) {
          const parsed = new Date(source.last_success);
          if (!Number.isNaN(parsed.getTime())) {
            const age = nowSec - parsed.getTime() / 1000;
            fresh = age < interval ? `Within ${hours} hours` : `${hours} hours or older`;
          }
        }
        const count = source.count !== null && source.count !== undefined ? source.count : "Unknown";
        const countAttr = typeof source.count === "number" ? String(source.count) : "";
        const err = source.error ? `<p class="error">${escapeHtml(source.error)}</p>` : "";
        return `
<article class="source" data-source="${escapeHtml(String(source.source || "").toLowerCase())}" data-status="${escapeHtml(source.status || "")}" data-state="${escapeHtml(state)}" data-count="${escapeHtml(countAttr)}">
  <div class="tags"><span class="${statusMeta[1]}">${statusMeta[0]}</span></div>
  <h3>${escapeHtml(source.source)}</h3>
  <dl>
    <dt>Last attempt</dt><dd>${formatUtcDate(source.last_attempt, true)}</dd>
    <dt>Last success</dt><dd>${formatUtcDate(source.last_success, true)}</dd>
    <dt>Latest successful yield</dt><dd>${escapeHtml(count)}</dd>
    <dt>Snapshot freshness</dt><dd>${escapeHtml(fresh)}</dd>
  </dl>
  ${err}
</article>`;
      })
      .join("");

    return `
<div class="toolbar"><h1>Sources</h1></div>
<section id="sources" aria-labelledby="source-heading">
  <div class="panel schedule">
    <div class="toolbar">
      <h2 id="source-heading">Source health</h2>
      ${refreshControl}
    </div>
    <dl>
      <dt>Refresh cadence</dt><dd>Every ${hours} hours (GitHub Actions)</dd>
      <dt>Last refresh</dt><dd>${refreshed}</dd>
      <dt>Next due</dt><dd>${nextDue}</dd>
      <dt>Latest check succeeded</dt><dd>${succeeded} of ${sources.length} sources</dd>
      <dt>Active yielding sources</dt><dd>${yieldingCount}</dd>
      <dt>Outages</dt><dd>${outageCount}</dd>
      <dt>Current listings</dt><dd>${escapeHtml(counts.listings)}</dd>
      <dt>Missing publication dates</dt><dd>${escapeHtml(counts.missing_dates)}</dd>
      <dt>Listings found on multiple sources</dt><dd>${escapeHtml(counts.multiple_sources)}</dd>
    </dl>
    <p class="meta">Sources with failed attempts keep their last successful snapshot. Snapshot generated ${formatUtcDate(data?.generated_at, true)}.</p>
    ${data?.error ? `<p class="error" role="status">${escapeHtml(data.error)}</p>` : ""}
  </div>
  <div class="sources-filter" role="region" aria-label="Filter sources">
    <label class="sources-search-label" for="source-search">
      <span class="sr-only">Search sources</span>
      <input type="search" id="source-search" placeholder="Filter ${sources.length} sources by name or error..." autocomplete="off">
    </label>
    <div class="sources-filter-buttons" role="group" aria-label="Filter sources by status">
      <button type="button" class="source-filter-btn is-active" data-source-filter="all" aria-pressed="true">All (${sources.length})</button>
      <button type="button" class="source-filter-btn" data-source-filter="yielding" aria-pressed="false">Yielding (${yieldingCount})</button>
      <button type="button" class="source-filter-btn" data-source-filter="error" aria-pressed="false">Outages (${outageCount})</button>
      <button type="button" class="source-filter-btn" data-source-filter="zero" aria-pressed="false">Zero yield (${zeroYieldCount})</button>
    </div>
    <p class="meta sources-filter-count" id="sources-filter-status" role="status">Showing ${sources.length} of ${sources.length} sources</p>
  </div>
  <div class="source-grid">${cards || "<p>No sources have reported yet.</p>"}</div>
  <p class="panel sources-empty" hidden>No sources match this filter.</p>
</section>`;
  }

  function filterJobsForRoute(jobs, path, nowSec, opts = {}) {
    const { appliedSet = null, dismissedSet = null } = opts || {};
    const applied = appliedSet instanceof Set ? appliedSet : appliedSet ? new Set(appliedSet) : null;
    const dismissed = dismissedSet instanceof Set ? dismissedSet : dismissedSet ? new Set(dismissedSet) : null;
    let list = jobs.filter((job) => {
      if (dismissed && dismissed.has(job.url)) return false;
      if (applied && applied.has(job.url)) return false;
      if (typeof job.expires_at === "number" && job.expires_at <= nowSec) return false;
      const srcs = job.sources || [];
      if ((job.stale || job.expires_at == null) && srcs.length && srcs.every((s) => s.startsWith("unstop:"))) {
        return false;
      }
      return true;
    });

    if (path === "/internships") {
      list = list.filter((j) => INTERNSHIP_TYPES.has(j.employment) && SPECIALIZED_CATEGORIES.has(j.category));
    } else if (path === "/jobs") {
      list = list.filter((j) => !INTERNSHIP_TYPES.has(j.employment) && SPECIALIZED_CATEGORIES.has(j.category));
    } else if (path === "/remote") {
      list = list.filter((j) => Boolean(j.is_remote));
    } else if (path === "/paid-work") {
      list = list.filter(
        (j) =>
          !j.stale &&
          (j.employment === "contract" || j.employment === "part-time") &&
          ["worldwide", "india", "uncertain"].includes(j.eligibility) &&
          Boolean(j.is_remote) &&
          j.pay?.status === "paid"
      );
    }
    return list;
  }

  function getJobsForRoute(path, savedSet, appliedSet, dismissedSet, nowSec) {
    if (path === "/saved") {
      const byUrl = new Map(catalogJobs.map((j) => [j.url, j]));
      const snapshots = getSavedSnapshots();
      const combined = new Set([...savedSet, ...appliedSet]);
      const out = [];
      for (const url of combined) {
        if (dismissedSet && dismissedSet.has(url)) continue;
        const job = byUrl.get(url) || snapshots[url];
        if (job) out.push(job);
      }
      return out;
    }
    return filterJobsForRoute(catalogJobs, path, nowSec, { appliedSet, dismissedSet });
  }

  function renderCatalogView(path, params) {
    const nowSec = Date.now() / 1000;
    const savedSet = getSavedSet();
    const appliedSet = getAppliedSet();
    const dismissedSet = getDismissedSet();
    const resume = getResume();
    const baseJobs = getJobsForRoute(path, savedSet, appliedSet, dismissedSet, nowSec);
    const activeFilters = path === "/saved" ? FILTERS : FILTERS.filter(([key]) => key !== "applied");

    const selected = {};
    for (const [key] of activeFilters) {
      selected[key] = params.get(key) || "";
    }
    selected.employment = employmentGroup(selected.employment);
    const sort = SORT_LABELS[params.get("sort")] ? params.get("sort") : DEFAULT_SORT;
    const search = params.get("q") || "";
    const parsedSearch = parseSearchQuery(search);

    if (sort === "random") {
      if (!activeSeed) activeSeed = generateSeed();
    }

    // Build filter option values from baseJobs
    const optionSets = {
      category: new Set(),
      eligibility: new Set(),
      employment: new Set(),
      source: new Set(),
      applied: new Set(["applied", "not-applied"]),
      freshness: new Set(path === "/saved" ? ["current", "stale", "expired"] : ["current", "stale"]),
    };
    for (const job of baseJobs) {
      if (job.category) optionSets.category.add(job.category);
      if (job.eligibility) optionSets.eligibility.add(job.eligibility);
      if (job.employment) optionSets.employment.add(employmentGroup(job.employment));
      for (const src of job.sources || []) {
        if (src) optionSets.source.add(src);
      }
    }

    const controlsHtml = activeFilters.map(([key, label]) => {
      let values;
      if (key === "experience") {
        values = [...EXPERIENCE_FILTER_OPTIONS];
        if (selected[key] && !values.includes(selected[key])) values.push(selected[key]);
      } else if (key === "pay") {
        values = [...PAY_FILTER_OPTIONS];
        if (selected[key] && !values.includes(selected[key])) values.push(selected[key]);
      } else if (key === "posted") {
        values = [...POSTED_FILTER_OPTIONS];
        if (selected[key] && !values.includes(selected[key])) values.push(selected[key]);
      } else {
        const set = new Set(optionSets[key]);
        if (selected[key]) set.add(selected[key]);
        values = Array.from(set).sort();
      }
      const choices = ['<option value="">Any</option>'].concat(
        values.map(
          (val) =>
            `<option value="${escapeHtml(val)}"${val === selected[key] ? " selected" : ""}>${escapeHtml(
              filterOptionLabel(key, val)
            )}</option>`
        )
      );
      return `<label>${label}<select name="${key}">${choices.join("")}</select></label>`;
    });

    const sortChoices = SORT_OPTIONS.map(
      ([key, label]) =>
        `<option value="${escapeHtml(key)}"${key === sort ? " selected" : ""}>${escapeHtml(label)}</option>`
    ).join("");
    controlsHtml.push(`<label>Sort by<select name="sort">${sortChoices}</select></label>`);

    const matched = baseJobs.filter((job) => {
      const emp = employmentGroup(job.employment);
      const isApplied = appliedSet.has(job.url) ? "applied" : "not-applied";
      const fresh = currentListingState(job, nowSec);
      if (selected.category && job.category !== selected.category) return false;
      if (selected.eligibility && job.eligibility !== selected.eligibility) return false;
      if (selected.employment && emp !== selected.employment) return false;
      if (selected.applied && isApplied !== selected.applied) return false;
      if (selected.freshness && fresh !== selected.freshness) return false;
      if (selected.source && !(job.sources || []).includes(selected.source)) return false;
      if (selected.experience) {
        const lvl = job.experience || "unspecified";
        if (selected.experience === "non-entry") {
          if (lvl === "entry-level") return false;
        } else if (lvl !== selected.experience) {
          return false;
        }
      }
      if (selected.pay && (job.pay?.status || "unspecified") !== selected.pay) return false;
      if (selected.posted && !matchesPosted(job, selected.posted, nowSec)) return false;
      return matchesSearch(job, parsedSearch);
    });

    const sorted = sortJobs(matched, sort, activeSeed);
    const slice = sorted.slice(0, visibleCount);
    const cardsHtml = slice.map((job) => renderListingCard(job, resume, savedSet, appliedSet, nowSec)).join("");
    const hasMore = sorted.length > visibleCount;
    const shuffleBtn =
      sort === "random"
        ? '<button type="button" class="button shuffle-button" id="shuffle-btn">Shuffle order</button>'
        : "";
    const heading =
      path === "/"
        ? ""
        : `<div class="toolbar"><h1>${escapeHtml(VIEWS[path])}</h1><a href="#resume" data-scroll-resume="1">Resume &amp; Backup</a></div>`;

    return `
${heading}
<section class="panel" aria-label="Catalog filters">
  <form class="filters" id="filter-form">
    <label class="search">Search listings<input type="search" name="q" value="${escapeHtml(search)}" placeholder="Keywords, skills, OR, -exclude"></label>
    ${controlsHtml.join("")}
    <div class="actions"><button type="submit" class="primary">Search</button><a href="#${path}" id="reset-filters">Reset</a></div>
  </form>
</section>
<section id="listings-section" aria-labelledby="listings-heading" data-seed="${escapeHtml(activeSeed)}">
  <div class="toolbar">
    <h2 id="listings-heading">Listings (${sorted.length})</h2>
    <div class="toolbar-meta"><p class="meta">${escapeHtml(SORT_LABELS[sort])}</p>${shuffleBtn}</div>
  </div>
  <div id="listing-results">${cardsHtml}</div>
  ${cardsHtml ? "" : '<p class="panel">No listings match this search.</p>'}
  <div class="actions pagination">
    ${hasMore ? '<button type="button" class="button" id="load-more">Load more</button>' : ""}
  </div>
  <p id="page-status" role="status" tabindex="-1"></p>
</section>
<section class="panel" id="resume">
  <h2>Resume &amp; local data</h2>
  <form id="resume-form">
    <label for="resume-text">Resume text</label>
    <textarea id="resume-text" name="resume" rows="5" spellcheck="false">${escapeHtml(resume)}</textarea>
    <p class="meta">Stored privately in your browser (localStorage) - never uploaded to any server. Save an empty field to clear it.</p>
    <div class="actions">
      <button type="submit" class="primary">Save resume</button>
      <button type="button" id="export-backup-btn">Export backup (.json)</button>
      <label class="button file-upload-button">Import backup (.json)<input type="file" id="import-backup-input" accept="application/json,.json" hidden></label>
    </div>
  </form>
</section>`;
  }

  function updateHeader(path) {
    document.title = `${VIEWS[path] || "All listings"} | Internship Finder`;
    const brand = document.querySelector("#brand-link");
    if (brand) {
      brand.setAttribute("aria-current", path === "/" ? "page" : "false");
    }
    for (const link of document.querySelectorAll("#workspace-nav a[data-route]")) {
      const route = link.dataset.route === "/applied" ? "/saved" : link.dataset.route;
      if (route === "/saved") {
        link.textContent = VIEWS["/saved"];
      }
      if (route === path) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
  }

  function render() {
    const main = document.querySelector("main#workspace");
    if (!main) return;
    const { path, params } = parseRoute();
    updateHeader(path);
    if (path === "/sources") {
      main.innerHTML = renderSourcesView(sourcesData);
    } else {
      main.innerHTML = renderCatalogView(path, params);
    }
  }

  function readFormParams(form) {
    const params = new URLSearchParams();
    for (const [key, value] of new FormData(form).entries()) {
      const str = String(value || "").trim();
      if (!str) continue;
      if (key === "sort" && str === DEFAULT_SORT) continue;
      params.set(key, str);
    }
    return params;
  }

  function findJobByUrl(url) {
    const inCatalog = catalogJobs.find((j) => j.url === url);
    if (inCatalog) return inCatalog;
    const snapshots = getSavedSnapshots();
    return snapshots[url] || null;
  }

  function attachEvents() {
    document.addEventListener("click", (event) => {
      const target = event.target instanceof Element ? event.target : null;
      if (!target) return;

      const scrollResume = target.closest('[data-scroll-resume="1"]');
      if (scrollResume) {
        event.preventDefault();
        document.querySelector("#resume")?.scrollIntoView({ behavior: "smooth" });
        document.querySelector("#resume-text")?.focus();
        return;
      }

      const card = target.closest(".listing");
      if (card) selectCard(card);

      const actionBtn = target.closest("button[data-action]");
      if (actionBtn && card) {
        const job = findJobByUrl(card.dataset.url);
        if (!job) return;
        const action = actionBtn.dataset.action;
        if (action === "save") {
          const next = card.dataset.saved !== "1";
          const state = setSavedState(job, next);
          const msg = state.saved ? "Listing saved locally." : "Removed from saved listings.";
          showToast(msg, state.saved ? "saved" : "neutral");
          render();
          const status = document.querySelector("#page-status");
          if (status) status.textContent = msg;
        } else if (action === "applied") {
          const { path } = parseRoute();
          const next = card.dataset.applied !== "1";
          const wasSaved = card.dataset.saved === "1";
          const state = setAppliedState(job, next);
          if (state.applied && path !== "/saved") {
            if (selectedUrl === job.url) selectedUrl = "";
            const msg = "Moved to Applied.";
            render();
            const status = document.querySelector("#page-status");
            if (status) status.textContent = msg;
            showToast(msg, "applied", {
              undoLabel: "Undo",
              onUndo: () => {
                setAppliedState(job, false);
                if (!wasSaved) setSavedState(job, false);
                const undoMsg = "Application status cleared.";
                render();
                const nextStatus = document.querySelector("#page-status");
                if (nextStatus) nextStatus.textContent = undoMsg;
                showToast(undoMsg, "neutral");
              },
            });
          } else {
            const msg = state.applied ? "Marked applied and saved locally." : "Application status cleared.";
            render();
            const status = document.querySelector("#page-status");
            if (status) status.textContent = msg;
            showToast(msg, state.applied ? "applied" : "neutral");
          }
        } else if (action === "dismiss") {
          setDismissedState(job, true);
          if (selectedUrl === job.url) selectedUrl = "";
          const msg = "Listing removed.";
          render();
          const status = document.querySelector("#page-status");
          if (status) status.textContent = msg;
          showToast(msg, "removed", {
            undoLabel: "Undo",
            onUndo: () => {
              setDismissedState(job, false);
              const restoredMsg = "Listing restored.";
              render();
              const nextStatus = document.querySelector("#page-status");
              if (nextStatus) nextStatus.textContent = restoredMsg;
              showToast(restoredMsg, "neutral");
            },
          });
        }
        return;
      }

      if (target.closest("#shuffle-btn")) {
        activeSeed = generateSeed();
        visibleCount = PAGE_SIZE;
        render();
        showToast("Shuffled listing order.", "neutral");
        return;
      }

      if (target.closest("#load-more")) {
        const prevCount = document.querySelectorAll("#listing-results .listing").length;
        visibleCount += PAGE_SIZE;
        render();
        const cards = document.querySelectorAll("#listing-results .listing");
        const added = Math.max(0, cards.length - prevCount);
        const status = document.querySelector("#page-status");
        if (status) {
          status.textContent = added
            ? `${added} more ${added === 1 ? "listing" : "listings"} loaded.`
            : "No more listings.";
        }
        cards[prevCount]?.querySelector("h3")?.focus();
        return;
      }

      if (target.closest("#reset-filters")) {
        event.preventDefault();
        const { path } = parseRoute();
        activeSeed = generateSeed();
        visibleCount = PAGE_SIZE;
        navigateTo(`#${path}`);
        return;
      }

      if (target.closest("#export-backup-btn")) {
        const payload = buildBackupPayload();
        const blob = new Blob([JSON.stringify(payload, null, 2) + "\n"], { type: "application/json" });
        const href = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = href;
        a.download = `internship-finder-backup-${new Date().toISOString().slice(0, 10)}.json`;
        document.body.append(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(href);
        showToast("Backup JSON downloaded.", "saved");
        return;
      }

      if (target.closest("#reload-catalog-btn")) {
        loadData(true);
        return;
      }

      const sourceFilterBtn = target.closest(".sources-filter button[data-source-filter]");
      if (sourceFilterBtn) {
        const filterBar = sourceFilterBtn.closest(".sources-filter");
        if (filterBar) {
          for (const btn of filterBar.querySelectorAll("button[data-source-filter]")) {
            const active = btn === sourceFilterBtn;
            btn.classList.toggle("is-active", active);
            btn.setAttribute("aria-pressed", active ? "true" : "false");
          }
        }
        applySourcesFilter();
      }
    });

    document.addEventListener("input", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.id === "source-search") {
        applySourcesFilter();
      }
    });

    document.addEventListener("change", (event) => {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.id === "import-backup-input") {
        const file = target.files?.[0];
        if (!file) return;
        file
          .text()
          .then((text) => {
            const summary = importBackupPayload(JSON.parse(text));
            render();
            const parts = [`${summary.saved} saved`, `${summary.applied} applied`];
            if (summary.dismissed) parts.push(`${summary.dismissed} dismissed`);
            showToast(`Imported backup (${parts.join(", ")}).`, "saved");
          })
          .catch(() => {
            showToast("Could not import backup JSON. Check the file format.", "error");
          })
          .finally(() => {
            target.value = "";
          });
        return;
      }

      if (target instanceof HTMLSelectElement && target.closest("#filter-form")) {
        const { path } = parseRoute();
        const params = readFormParams(target.closest("#filter-form"));
        visibleCount = PAGE_SIZE;
        navigateTo(buildHash(path, params));
      }
    });

    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) return;

      if (form.id === "filter-form") {
        event.preventDefault();
        const { path } = parseRoute();
        const params = readFormParams(form);
        visibleCount = PAGE_SIZE;
        navigateTo(buildHash(path, params));
        return;
      }

      if (form.id === "resume-form") {
        event.preventDefault();
        const value = form.querySelector("#resume-text")?.value || "";
        setResume(value);
        render();
        const msg = value.trim() ? "Resume saved locally and fit details updated." : "Resume cleared.";
        const status = document.querySelector("#page-status");
        if (status) status.textContent = msg;
        showToast(msg, "saved");
      }
    });

    window.addEventListener("hashchange", () => {
      visibleCount = PAGE_SIZE;
      activeSeed = generateSeed();
      render();
    });
  }

  async function loadData(showNotice = false) {
    const main = document.querySelector("main#workspace");
    try {
      const [catResp, srcResp] = await Promise.all([
        fetch("./data/catalog.json", { cache: "no-cache" }),
        fetch("./data/sources.json", { cache: "no-cache" }),
      ]);
      if (!catResp.ok) throw new Error("Failed to load catalog.json");
      const catalog = await catResp.json();
      catalogJobs = Array.isArray(catalog.jobs) ? catalog.jobs : [];
      sourcesData = srcResp.ok ? await srcResp.json() : null;
      activeSeed = generateSeed();
      render();
      if (showNotice) showToast("Reloaded latest catalog snapshot.", "neutral");
    } catch {
      if (main) {
        main.innerHTML =
          '<p class="panel error">Could not load catalog data. Make sure the static site was built with <code>python -m internship_finder export-static</code>.</p>';
      }
    }
  }

  if (typeof window !== "undefined" && typeof document !== "undefined") {
    attachEvents();
    loadData(false);
  }

  if (typeof globalThis !== "undefined") {
    globalThis.__INTERNSHIP_FINDER_STATIC__ = {
      VIEWS,
      STORAGE_KEYS,
      assessFit,
      compactLocation,
      filterJobsForRoute,
      getJobsForRoute,
      getSavedSet,
      getAppliedSet,
      getDismissedSet,
      setSavedState,
      setAppliedState,
      setDismissedState,
      buildBackupPayload,
      importBackupPayload,
      parseRoute,
      parseSearchQuery,
      matchesSearch,
      matchesPosted,
      sortJobs,
      optionLabel,
      safeHttpUrl,
      renderListingCard,
      renderCatalogView,
      renderSourcesView,
      showToast,
    };
  }
})();
