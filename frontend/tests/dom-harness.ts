const HTML_ENTITIES: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  "#39": "'",
};

const VOID_TAGS = new Set([
  "area",
  "base",
  "br",
  "col",
  "embed",
  "hr",
  "img",
  "input",
  "link",
  "meta",
  "param",
  "source",
  "track",
  "wbr",
]);

function decodeEntities(raw: string): string {
  return raw.replace(/&(amp|lt|gt|quot|#39);/g, (_match, key: string) => HTML_ENTITIES[key] ?? _match);
}

function camelToKebab(name: string): string {
  return name.replace(/[A-Z]/g, (ch) => `-${ch.toLowerCase()}`);
}

function kebabToCamel(name: string): string {
  return name.replace(/-([a-z])/g, (_match, ch: string) => ch.toUpperCase());
}

export interface EventListenerOptionsLike {
  capture?: boolean;
  once?: boolean;
  passive?: boolean;
}

type EventCallback = (event: TestEvent) => void;

interface ListenerEntry {
  callback: EventCallback;
  once: boolean;
}

export class TestEvent {
  readonly type: string;
  readonly bubbles: boolean;
  readonly cancelable: boolean;
  readonly timeStamp: number;
  target: TestNode | null = null;
  currentTarget: TestNode | null = null;
  defaultPrevented = false;
  propagationStopped = false;
  immediatePropagationStopped = false;
  key = "";

  constructor(type: string, init?: { bubbles?: boolean; cancelable?: boolean; key?: string }) {
    this.type = type;
    this.bubbles = init?.bubbles ?? false;
    this.cancelable = init?.cancelable ?? false;
    this.timeStamp = Date.now();
    this.key = init?.key ?? "";
  }

  preventDefault(): void {
    if (this.cancelable) {
      this.defaultPrevented = true;
    }
  }

  stopPropagation(): void {
    this.propagationStopped = true;
  }

  stopImmediatePropagation(): void {
    this.immediatePropagationStopped = true;
    this.propagationStopped = true;
  }
}

export class TestClassList {
  private readonly owner: TestElement;

  constructor(owner: TestElement) {
    this.owner = owner;
  }

  private readSet(): Set<string> {
    const raw = this.owner.getAttribute("class") ?? "";
    return new Set(raw.split(/\s+/).filter(Boolean));
  }

  private writeSet(set: Set<string>): void {
    const joined = Array.from(set).join(" ");
    if (joined) {
      this.owner.setAttribute("class", joined);
    } else {
      this.owner.removeAttribute("class");
    }
  }

  add(...tokens: string[]): void {
    const set = this.readSet();
    for (const token of tokens) {
      if (token) set.add(token);
    }
    this.writeSet(set);
  }

  remove(...tokens: string[]): void {
    const set = this.readSet();
    for (const token of tokens) {
      set.delete(token);
    }
    this.writeSet(set);
  }

  contains(token: string): boolean {
    return this.readSet().has(token);
  }

  toggle(token: string, force?: boolean): boolean {
    const set = this.readSet();
    const shouldAdd = force ?? !set.has(token);
    if (shouldAdd) {
      set.add(token);
    } else {
      set.delete(token);
    }
    this.writeSet(set);
    return shouldAdd;
  }
}

export class TestStyleDeclaration {
  private readonly map = new Map<string, string>();
  private readonly owner: TestElement;
  readonly proxy: Record<string, string | ((...args: string[]) => void)>;

  constructor(owner: TestElement) {
    this.owner = owner;
    const self = this;
    const target: Record<string, string | ((...args: string[]) => void)> = {
      setProperty(name: string, value: string): void {
        self.setProperty(name, value);
      },
      removeProperty(name: string): string {
        return self.removeProperty(name);
      },
      getPropertyValue(name: string): string {
        return self.getPropertyValue(name);
      },
    };

    this.proxy = new Proxy(target, {
      get(obj, prop) {
        if (typeof prop !== "string") return Reflect.get(obj, prop);
        if (prop === "cssText") return self.cssText;
        if (prop in obj) return obj[prop];
        return self.getPropertyValue(prop);
      },
      set(_obj, prop, value) {
        if (typeof prop !== "string") return true;
        if (prop === "cssText") {
          self.cssText = String(value ?? "");
          return true;
        }
        self.setProperty(prop, String(value ?? ""));
        return true;
      },
    });
  }

  get cssText(): string {
    return Array.from(this.map.entries())
      .map(([k, v]) => `${k}: ${v};`)
      .join(" ");
  }

  set cssText(raw: string) {
    this.map.clear();
    for (const part of raw.split(";")) {
      const idx = part.indexOf(":");
      if (idx === -1) continue;
      const key = part.slice(0, idx).trim().toLowerCase();
      const val = part.slice(idx + 1).trim();
      if (key && val) {
        this.map.set(key, val);
      }
    }
    this.syncAttribute();
  }

  setProperty(name: string, value: string): void {
    const key = camelToKebab(name).toLowerCase();
    const trimmed = String(value ?? "").trim();
    if (!trimmed) {
      this.map.delete(key);
    } else {
      this.map.set(key, trimmed);
    }
    this.syncAttribute();
  }

  removeProperty(name: string): string {
    const key = camelToKebab(name).toLowerCase();
    const prev = this.map.get(key) ?? "";
    this.map.delete(key);
    this.syncAttribute();
    return prev;
  }

  getPropertyValue(name: string): string {
    const key = camelToKebab(name).toLowerCase();
    return this.map.get(key) ?? "";
  }

  private syncAttribute(): void {
    const text = this.cssText;
    if (text) {
      this.owner.setRawAttribute("style", text);
    } else {
      this.owner.removeRawAttribute("style");
    }
  }
}

interface ParsedSelector {
  tag: string | null;
  id: string | null;
  classes: string[];
  attrs: Array<{ name: string; value: string | null }>;
}

function parseSimpleSelector(raw: string): ParsedSelector | null {
  const selector = raw.trim();
  if (!selector) return null;

  const result: ParsedSelector = { tag: null, id: null, classes: [], attrs: [] };
  let idx = 0;

  const tagMatch = selector.slice(idx).match(/^[A-Za-z][A-Za-z0-9-]*/);
  if (tagMatch) {
    result.tag = tagMatch[0].toUpperCase();
    idx += tagMatch[0].length;
  } else if (selector[idx] === "*") {
    idx += 1;
  }

  while (idx < selector.length) {
    const ch = selector[idx];
    if (ch === ".") {
      const m = selector.slice(idx + 1).match(/^[A-Za-z0-9_-]+/);
      if (!m) return null;
      result.classes.push(m[0]);
      idx += 1 + m[0].length;
      continue;
    }
    if (ch === "#") {
      const m = selector.slice(idx + 1).match(/^[A-Za-z0-9_-]+/);
      if (!m) return null;
      result.id = m[0];
      idx += 1 + m[0].length;
      continue;
    }
    if (ch === "[") {
      const end = selector.indexOf("]", idx + 1);
      if (end === -1) return null;
      const body = selector.slice(idx + 1, end).trim();
      const eq = body.indexOf("=");
      if (eq === -1) {
        result.attrs.push({ name: body.toLowerCase(), value: null });
      } else {
        const name = body.slice(0, eq).trim().toLowerCase();
        const rawVal = body.slice(eq + 1).trim();
        const unquoted = rawVal.replace(/^["']|["']$/g, "");
        result.attrs.push({ name, value: unquoted });
      }
      idx = end + 1;
      continue;
    }
    return null;
  }

  return result;
}

function matchesSimpleSelector(el: TestElement, parsed: ParsedSelector): boolean {
  if (parsed.tag && el.tagName !== parsed.tag) return false;
  if (parsed.id && el.id !== parsed.id) return false;
  for (const cls of parsed.classes) {
    if (!el.classList.contains(cls)) return false;
  }
  for (const attr of parsed.attrs) {
    if (attr.value === null) {
      if (!el.hasAttribute(attr.name)) return false;
    } else if (el.getAttribute(attr.name) !== attr.value) {
      return false;
    }
  }
  return true;
}

function matchesSelectorList(el: TestElement, selectorList: string): boolean {
  const parts = selectorList.split(",");
  for (const part of parts) {
    const tokens = part.trim().split(/\s+/).filter(Boolean);
    if (tokens.length === 0) continue;
    const last = parseSimpleSelector(tokens[tokens.length - 1]);
    if (!last || !matchesSimpleSelector(el, last)) continue;
    if (tokens.length === 1) return true;

    let cursor: TestElement | null = el.parentElement;
    let tokenIdx = tokens.length - 2;
    while (cursor && tokenIdx >= 0) {
      const ancestorSel = parseSimpleSelector(tokens[tokenIdx]);
      if (ancestorSel && matchesSimpleSelector(cursor, ancestorSel)) {
        tokenIdx -= 1;
      }
      cursor = cursor.parentElement;
    }
    if (tokenIdx < 0) return true;
  }
  return false;
}

function parseAttributes(attrText: string): Array<[string, string]> {
  const out: Array<[string, string]> = [];
  const re = /([:@A-Za-z_][A-Za-z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(attrText)) !== null) {
    const name = match[1].toLowerCase();
    const rawVal = match[2] ?? match[3] ?? match[4] ?? "";
    out.push([name, decodeEntities(rawVal)]);
  }
  return out;
}

function parseHtmlFragment(html: string, ownerDocument: TestDocument): TestNode[] {
  const root = new TestElement("template", ownerDocument);
  const stack: TestElement[] = [root];
  const tokenRe = /<!--[\s\S]*?-->|<\/([A-Za-z][A-Za-z0-9-]*)\s*>|<([A-Za-z][A-Za-z0-9-]*)((?:[^>"']|"[^"]*"|'[^']*')*)\/?>|([^<]+)/g;
  let match: RegExpExecArray | null;

  while ((match = tokenRe.exec(html)) !== null) {
    const raw = match[0];
    if (raw.startsWith("<!--")) {
      const content = raw.slice(4, -3);
      stack[stack.length - 1].appendChild(ownerDocument.createComment(content));
      continue;
    }
    if (match[1]) {
      const closeTag = match[1].toUpperCase();
      for (let i = stack.length - 1; i > 0; i -= 1) {
        if (stack[i].tagName === closeTag) {
          stack.length = i;
          break;
        }
      }
      continue;
    }
    if (match[2]) {
      const tag = match[2].toLowerCase();
      const attrRaw = match[3] ?? "";
      const selfClosing = raw.endsWith("/>") || VOID_TAGS.has(tag);
      const el = ownerDocument.createElement(tag);
      for (const [k, v] of parseAttributes(attrRaw)) {
        el.setAttribute(k, v);
      }
      stack[stack.length - 1].appendChild(el);
      if (!selfClosing) {
        stack.push(el);
      }
      continue;
    }
    if (match[4]) {
      stack[stack.length - 1].appendChild(ownerDocument.createTextNode(decodeEntities(match[4])));
    }
  }

  return Array.from(root.childNodes);
}

export class TestNode {
  readonly nodeType: number;
  readonly ownerDocument: TestDocument | null;
  parentNode: TestNode | null = null;
  readonly childNodes: TestNode[] = [];
  private readonly listeners = new Map<string, ListenerEntry[]>();

  constructor(nodeType: number, ownerDocument: TestDocument | null) {
    this.nodeType = nodeType;
    this.ownerDocument = ownerDocument;
  }

  get parentElement(): TestElement | null {
    return this.parentNode instanceof TestElement ? this.parentNode : null;
  }

  get firstChild(): TestNode | null {
    return this.childNodes[0] ?? null;
  }

  get lastChild(): TestNode | null {
    return this.childNodes[this.childNodes.length - 1] ?? null;
  }

  get nextSibling(): TestNode | null {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    if (idx === -1 || idx + 1 >= this.parentNode.childNodes.length) return null;
    return this.parentNode.childNodes[idx + 1] ?? null;
  }

  get previousSibling(): TestNode | null {
    if (!this.parentNode) return null;
    const idx = this.parentNode.childNodes.indexOf(this);
    if (idx <= 0) return null;
    return this.parentNode.childNodes[idx - 1] ?? null;
  }

  get isConnected(): boolean {
    const doc = this.ownerDocument;
    if (!doc) return false;
    let cursor: TestNode | null = this;
    while (cursor) {
      if (cursor === doc.documentElement) return true;
      cursor = cursor.parentNode;
    }
    return false;
  }

  get textContent(): string {
    return this.childNodes.map((child) => child.textContent).join("");
  }

  set textContent(value: string) {
    for (const child of this.childNodes) {
      child.parentNode = null;
    }
    this.childNodes.length = 0;
    if (value && this.ownerDocument) {
      this.appendChild(this.ownerDocument.createTextNode(String(value)));
    }
  }

  get nodeValue(): string | null {
    return null;
  }

  set nodeValue(_val: string | null) {
    // Base node ignores nodeValue assignment.
  }

  appendChild<T extends TestNode>(node: T): T {
    if (node instanceof TestDocumentFragment) {
      const items = Array.from(node.childNodes);
      for (const item of items) {
        this.appendChild(item);
      }
      return node;
    }
    if (node.parentNode) {
      node.parentNode.removeChild(node);
    }
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }

  insertBefore<T extends TestNode>(node: T, referenceNode: TestNode | null): T {
    if (node instanceof TestDocumentFragment) {
      const items = Array.from(node.childNodes);
      for (const item of items) {
        this.insertBefore(item, referenceNode);
      }
      return node;
    }
    if (node.parentNode) {
      node.parentNode.removeChild(node);
    }
    if (!referenceNode) {
      return this.appendChild(node);
    }
    const idx = this.childNodes.indexOf(referenceNode);
    if (idx === -1) {
      return this.appendChild(node);
    }
    node.parentNode = this;
    this.childNodes.splice(idx, 0, node);
    return node;
  }

  cloneNode(_deep = false): TestNode {
    return new TestNode(this.nodeType, this.ownerDocument);
  }

  removeChild<T extends TestNode>(node: T): T {
    const idx = this.childNodes.indexOf(node);
    if (idx !== -1) {
      this.childNodes.splice(idx, 1);
      node.parentNode = null;
    }
    return node;
  }

  remove(): void {
    if (this.parentNode) {
      this.parentNode.removeChild(this);
    }
  }

  contains(other: TestNode | null): boolean {
    let cursor: TestNode | null = other;
    while (cursor) {
      if (cursor === this) return true;
      cursor = cursor.parentNode;
    }
    return false;
  }

  addEventListener(type: string, callback: EventCallback, options?: EventListenerOptionsLike | boolean): void {
    const list = this.listeners.get(type) ?? [];
    const once = typeof options === "object" && Boolean(options?.once);
    if (!list.some((item) => item.callback === callback)) {
      list.push({ callback, once });
      this.listeners.set(type, list);
    }
  }

  removeEventListener(type: string, callback: EventCallback): void {
    const list = this.listeners.get(type);
    if (!list) return;
    const next = list.filter((item) => item.callback !== callback);
    if (next.length > 0) {
      this.listeners.set(type, next);
    } else {
      this.listeners.delete(type);
    }
  }

  dispatchEvent(event: TestEvent): boolean {
    event.target = this;
    let cursor: TestNode | null = this;
    while (cursor) {
      event.currentTarget = cursor;
      const list = cursor.listeners.get(event.type);
      if (list) {
        for (const entry of Array.from(list)) {
          if (entry.once) {
            cursor.removeEventListener(event.type, entry.callback);
          }
          entry.callback(event);
          if (event.immediatePropagationStopped) break;
        }
      }
      if (!event.bubbles || event.propagationStopped) break;
      cursor = cursor.parentNode;
    }
    event.currentTarget = null;
    return !event.defaultPrevented;
  }
}

export class TestTextNode extends TestNode {
  private content: string;

  constructor(content: string, ownerDocument: TestDocument) {
    super(3, ownerDocument);
    this.content = content;
  }

  override get textContent(): string {
    return this.content;
  }

  override set textContent(value: string) {
    this.content = String(value ?? "");
  }

  override get nodeValue(): string {
    return this.content;
  }

  override set nodeValue(val: string | null) {
    this.content = String(val ?? "");
  }

  override cloneNode(_deep = false): TestTextNode {
    return new TestTextNode(this.content, this.ownerDocument as TestDocument);
  }
}

export class TestCommentNode extends TestNode {
  private content: string;

  constructor(content: string, ownerDocument: TestDocument) {
    super(8, ownerDocument);
    this.content = content;
  }

  override get textContent(): string {
    return "";
  }

  override get nodeValue(): string {
    return this.content;
  }

  override set nodeValue(val: string | null) {
    this.content = String(val ?? "");
  }

  override cloneNode(_deep = false): TestCommentNode {
    return new TestCommentNode(this.content, this.ownerDocument as TestDocument);
  }
}

export class TestDocumentFragment extends TestNode {
  constructor(ownerDocument: TestDocument) {
    super(11, ownerDocument);
  }

  override cloneNode(deep = false): TestDocumentFragment {
    const copy = new TestDocumentFragment(this.ownerDocument as TestDocument);
    if (deep) {
      for (const child of this.childNodes) {
        copy.appendChild(child.cloneNode(true));
      }
    }
    return copy;
  }
}

export class TestElement extends TestNode {
  readonly tagName: string;
  readonly nodeName: string;
  readonly namespaceURI: string;
  readonly attributes = new Map<string, string>();
  readonly classList: TestClassList;
  readonly dataset: Record<string, string | undefined>;
  readonly style: Record<string, string | ((...args: string[]) => void)>;
  private readonly styleDecl: TestStyleDeclaration;
  private internalValue = "";
  tabIndex = 0;
  scrollWidth = 0;
  clientWidth = 0;
  scrollLeft = 0;
  scrollTop = 0;

  constructor(tag: string, ownerDocument: TestDocument, namespaceURI = "http://www.w3.org/1999/xhtml") {
    super(1, ownerDocument);
    this.tagName = tag.toUpperCase();
    this.nodeName = this.tagName;
    this.namespaceURI = namespaceURI;
    this.classList = new TestClassList(this);
    this.styleDecl = new TestStyleDeclaration(this);
    this.style = this.styleDecl.proxy;

    const self = this;
    this.dataset = new Proxy<Record<string, string | undefined>>(
      {},
      {
        get(_target, prop) {
          if (typeof prop !== "string") return undefined;
          const attrName = `data-${camelToKebab(prop)}`;
          return self.getAttribute(attrName) ?? undefined;
        },
        set(_target, prop, value) {
          if (typeof prop !== "string") return true;
          const attrName = `data-${camelToKebab(prop)}`;
          if (value === undefined) {
            self.removeAttribute(attrName);
          } else {
            self.setAttribute(attrName, String(value));
          }
          return true;
        },
        deleteProperty(_target, prop) {
          if (typeof prop !== "string") return true;
          self.removeAttribute(`data-${camelToKebab(prop)}`);
          return true;
        },
        ownKeys() {
          const keys: string[] = [];
          for (const attr of self.attributes.keys()) {
            if (attr.startsWith("data-")) {
              keys.push(kebabToCamel(attr.slice(5)));
            }
          }
          return keys;
        },
        getOwnPropertyDescriptor(_target, prop) {
          if (typeof prop !== "string") return undefined;
          const attrName = `data-${camelToKebab(prop)}`;
          if (!self.hasAttribute(attrName)) return undefined;
          return {
            configurable: true,
            enumerable: true,
            value: self.getAttribute(attrName) ?? undefined,
          };
        },
      },
    );
  }

  get children(): TestElement[] {
    return this.childNodes.filter((n): n is TestElement => n instanceof TestElement);
  }

  get nextElementSibling(): TestElement | null {
    let cursor = this.nextSibling;
    while (cursor) {
      if (cursor instanceof TestElement) return cursor;
      cursor = cursor.nextSibling;
    }
    return null;
  }

  get id(): string {
    return this.getAttribute("id") ?? "";
  }

  set id(val: string) {
    this.setAttribute("id", String(val ?? ""));
  }

  get className(): string {
    return this.getAttribute("class") ?? "";
  }

  set className(val: string) {
    const text = String(val ?? "");
    if (text) {
      this.setAttribute("class", text);
    } else {
      this.removeAttribute("class");
    }
  }

  get hidden(): boolean {
    return this.hasAttribute("hidden");
  }

  set hidden(val: boolean) {
    if (val) {
      this.setAttribute("hidden", "");
    } else {
      this.removeAttribute("hidden");
    }
  }

  get disabled(): boolean {
    return this.hasAttribute("disabled");
  }

  set disabled(val: boolean) {
    if (val) {
      this.setAttribute("disabled", "");
    } else {
      this.removeAttribute("disabled");
    }
  }

  get open(): boolean {
    return this.hasAttribute("open");
  }

  set open(val: boolean) {
    if (val) {
      this.setAttribute("open", "");
    } else {
      this.removeAttribute("open");
    }
  }

  get src(): string {
    return this.getAttribute("src") ?? "";
  }

  set src(val: string) {
    this.setAttribute("src", String(val ?? ""));
  }

  get alt(): string {
    return this.getAttribute("alt") ?? "";
  }

  set alt(val: string) {
    this.setAttribute("alt", String(val ?? ""));
  }

  get href(): string {
    return this.getAttribute("href") ?? "";
  }

  set href(val: string) {
    this.setAttribute("href", String(val ?? ""));
  }

  get type(): string {
    return this.getAttribute("type") ?? "";
  }

  set type(val: string) {
    this.setAttribute("type", String(val ?? ""));
  }

  get lang(): string {
    return this.getAttribute("lang") ?? "";
  }

  set lang(val: string) {
    this.setAttribute("lang", String(val ?? ""));
  }

  get value(): string {
    return this.internalValue;
  }

  set value(val: string) {
    this.internalValue = String(val ?? "");
  }

  get innerHTML(): string {
    return this.textContent;
  }

  set innerHTML(html: string) {
    for (const child of this.childNodes) {
      child.parentNode = null;
    }
    this.childNodes.length = 0;
    const raw = String(html ?? "");
    if (!raw || !this.ownerDocument) return;
    const parsed = parseHtmlFragment(raw, this.ownerDocument);
    for (const node of parsed) {
      this.appendChild(node);
    }
  }

  override cloneNode(deep = false): TestElement {
    const doc = this.ownerDocument as TestDocument;
    const copy = new TestElement(this.tagName.toLowerCase(), doc, this.namespaceURI);
    for (const [k, v] of this.attributes.entries()) {
      copy.setAttribute(k, v);
    }
    copy.internalValue = this.internalValue;
    copy.tabIndex = this.tabIndex;
    if (deep) {
      for (const child of this.childNodes) {
        copy.appendChild(child.cloneNode(true));
      }
    }
    return copy;
  }

  setRawAttribute(name: string, value: string): void {
    this.attributes.set(name.toLowerCase(), value);
  }

  removeRawAttribute(name: string): void {
    this.attributes.delete(name.toLowerCase());
  }

  setAttribute(name: string, value: string): void {
    const key = name.toLowerCase();
    const str = String(value);
    this.attributes.set(key, str);
    if (key === "style") {
      this.styleDecl.cssText = str;
    } else if (key === "value") {
      this.internalValue = str;
    }
  }

  setAttributeNS(_ns: string | null, name: string, value: string): void {
    this.setAttribute(name, value);
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name.toLowerCase()) ?? null;
  }

  removeAttribute(name: string): void {
    this.attributes.delete(name.toLowerCase());
  }

  removeAttributeNS(_ns: string | null, name: string): void {
    this.removeAttribute(name);
  }

  hasAttribute(name: string): boolean {
    return this.attributes.has(name.toLowerCase());
  }

  insertAdjacentElement(position: "beforebegin" | "afterbegin" | "beforeend" | "afterend", element: TestElement): TestElement | null {
    if (position === "afterbegin") {
      return this.insertBefore(element, this.firstChild);
    }
    if (position === "beforeend") {
      return this.appendChild(element);
    }
    if (!this.parentNode) return null;
    if (position === "beforebegin") {
      return this.parentNode.insertBefore(element, this);
    }
    return this.parentNode.insertBefore(element, this.nextSibling);
  }

  querySelectorAll(selector: string): TestElement[] {
    const out: TestElement[] = [];
    const visit = (node: TestNode): void => {
      for (const child of node.childNodes) {
        if (child instanceof TestElement) {
          if (matchesSelectorList(child, selector)) {
            out.push(child);
          }
          visit(child);
        }
      }
    };
    visit(this);
    return out;
  }

  querySelector(selector: string): TestElement | null {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  closest(selector: string): TestElement | null {
    let cursor: TestElement | null = this;
    while (cursor) {
      if (matchesSelectorList(cursor, selector)) return cursor;
      cursor = cursor.parentElement;
    }
    return null;
  }

  showModal(): void {
    this.open = true;
  }

  close(): void {
    this.open = false;
  }

  getAnimations(): unknown[] {
    return [];
  }

  focus(_options?: { preventScroll?: boolean }): void {
    if (this.ownerDocument) {
      this.ownerDocument.activeElement = this;
    }
  }

  scrollIntoView(_options?: { block?: string; inline?: string }): void {
    // No-op in headless test harness.
  }

  click(): void {
    if (this.tagName === "BUTTON" && this.disabled) {
      return;
    }
    this.dispatchEvent(new TestEvent("click", { bubbles: true, cancelable: true }));
  }
}

export class TestTemplateElement extends TestElement {
  readonly content: TestDocumentFragment;

  constructor(ownerDocument: TestDocument) {
    super("template", ownerDocument);
    this.content = new TestDocumentFragment(ownerDocument);
  }

  override get innerHTML(): string {
    return this.content.textContent;
  }

  override set innerHTML(html: string) {
    for (const child of this.content.childNodes) {
      child.parentNode = null;
    }
    this.content.childNodes.length = 0;
    const raw = String(html ?? "");
    if (!raw || !this.ownerDocument) return;
    const parsed = parseHtmlFragment(raw, this.ownerDocument);
    for (const node of parsed) {
      this.content.appendChild(node);
    }
  }

  override cloneNode(deep = false): TestTemplateElement {
    const copy = new TestTemplateElement(this.ownerDocument as TestDocument);
    for (const [k, v] of this.attributes.entries()) {
      copy.setAttribute(k, v);
    }
    if (deep) {
      for (const child of this.content.childNodes) {
        copy.content.appendChild(child.cloneNode(true));
      }
    }
    return copy;
  }
}

export class TestMetaElement extends TestElement {
  constructor(ownerDocument: TestDocument) {
    super("meta", ownerDocument);
  }

  get name(): string {
    return this.getAttribute("name") ?? "";
  }

  set name(val: string) {
    this.setAttribute("name", String(val ?? ""));
  }

  get content(): string {
    return this.getAttribute("content") ?? "";
  }

  set content(val: string) {
    this.setAttribute("content", String(val ?? ""));
  }

  override cloneNode(_deep = false): TestMetaElement {
    const copy = new TestMetaElement(this.ownerDocument as TestDocument);
    for (const [k, v] of this.attributes.entries()) {
      copy.setAttribute(k, v);
    }
    return copy;
  }
}

export class TestSVGElement extends TestElement {
  constructor(tag: string, ownerDocument: TestDocument) {
    super(tag, ownerDocument, "http://www.w3.org/2000/svg");
  }

  override cloneNode(deep = false): TestSVGElement {
    const doc = this.ownerDocument as TestDocument;
    const copy = new TestSVGElement(this.tagName.toLowerCase(), doc);
    for (const [k, v] of this.attributes.entries()) {
      copy.setAttribute(k, v);
    }
    if (deep) {
      for (const child of this.childNodes) {
        copy.appendChild(child.cloneNode(true));
      }
    }
    return copy;
  }
}

export class TestDocument extends TestNode {
  readonly documentElement: TestElement;
  readonly head: TestElement;
  readonly body: TestElement;
  activeElement: TestElement | null = null;
  title = "";

  constructor() {
    super(9, null);
    this.documentElement = new TestElement("html", this);
    this.head = new TestElement("head", this);
    this.body = new TestElement("body", this);
    this.documentElement.parentNode = this;
    this.childNodes.push(this.documentElement);
    this.documentElement.appendChild(this.head);
    this.documentElement.appendChild(this.body);
  }

  createElement(tag: string, _options?: unknown): TestElement {
    const lower = tag.toLowerCase();
    if (lower === "template") {
      return new TestTemplateElement(this);
    }
    if (lower === "meta") {
      return new TestMetaElement(this);
    }
    return new TestElement(tag, this);
  }

  createElementNS(ns: string, tag: string): TestElement {
    if (ns === "http://www.w3.org/2000/svg") {
      return new TestSVGElement(tag, this);
    }
    return new TestElement(tag, this, ns);
  }

  createTextNode(text: string): TestTextNode {
    return new TestTextNode(text, this);
  }

  createComment(text: string): TestCommentNode {
    return new TestCommentNode(text, this);
  }

  querySelector(selector: string): TestElement | null {
    return this.documentElement.querySelector(selector);
  }

  querySelectorAll(selector: string): TestElement[] {
    return this.documentElement.querySelectorAll(selector);
  }
}

export class MemoryStorage {
  private readonly store = new Map<string, string>();

  get length(): number {
    return this.store.size;
  }

  clear(): void {
    this.store.clear();
  }

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  key(index: number): string | null {
    return Array.from(this.store.keys())[index] ?? null;
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }
}

export interface ObjectUrlTracker {
  readonly created: string[];
  readonly revoked: string[];
  readonly active: Set<string>;
  reset(): void;
  restore(): void;
}

export interface DomTestEnv {
  readonly document: TestDocument;
  readonly localStorage: MemoryStorage;
  readonly objectUrls: ObjectUrlTracker;
  createMountPoint(): TestElement;
  restore(): void;
}

function createObjectUrlTracker(): ObjectUrlTracker {
  const originalCreate = URL.createObjectURL;
  const originalRevoke = URL.revokeObjectURL;
  const created: string[] = [];
  const revoked: string[] = [];
  const active = new Set<string>();
  let seq = 0;

  URL.createObjectURL = (_obj: Blob | MediaSource): string => {
    seq += 1;
    const url = `blob:doc-tor-test/${seq}`;
    created.push(url);
    active.add(url);
    return url;
  };

  URL.revokeObjectURL = (url: string): void => {
    revoked.push(url);
    active.delete(url);
  };

  return {
    created,
    revoked,
    active,
    reset() {
      created.length = 0;
      revoked.length = 0;
      active.clear();
      seq = 0;
    },
    restore() {
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    },
  };
}

function setGlobal(name: string, value: unknown): PropertyDescriptor | undefined {
  const prev = Object.getOwnPropertyDescriptor(globalThis, name);
  Object.defineProperty(globalThis, name, {
    configurable: true,
    writable: true,
    value,
  });
  return prev;
}

export function installDomEnvironment(): DomTestEnv {
  const doc = new TestDocument();
  const storage = new MemoryStorage();
  const objectUrls = createObjectUrlTracker();

  const historyObj = {
    state: null as unknown,
    length: 1,
    scrollRestoration: "auto",
    pushState(_data: unknown, _unused: string, _url?: string | URL | null) {
      historyObj.length += 1;
    },
    replaceState(data: unknown, _unused: string, _url?: string | URL | null) {
      historyObj.state = data;
    },
    go(_delta?: number) {
      // No-op in headless test harness.
    },
    back() {
      // No-op in headless test harness.
    },
    forward() {
      // No-op in headless test harness.
    },
  };

  const locationObj = {
    href: "http://localhost/",
    origin: "http://localhost",
    protocol: "http:",
    host: "localhost",
    hostname: "localhost",
    port: "",
    pathname: "/",
    search: "",
    hash: "",
  };

  const windowObj = {
    document: doc,
    localStorage: storage,
    history: historyObj,
    location: locationObj,
    URL,
    CSS: { supports: () => false },
    pageXOffset: 0,
    pageYOffset: 0,
    scrollX: 0,
    scrollY: 0,
    scrollTo: () => undefined,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    confirm: () => true,
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
    getComputedStyle: () => ({ display: "block" }),
    Element: TestElement,
    HTMLElement: TestElement,
    SVGElement: TestSVGElement,
    Node: TestNode,
    DocumentFragment: TestDocumentFragment,
  };

  const savedDescriptors = new Map<string, PropertyDescriptor | undefined>([
    ["window", setGlobal("window", windowObj)],
    ["document", setGlobal("document", doc)],
    ["history", setGlobal("history", historyObj)],
    ["location", setGlobal("location", locationObj)],
    ["Node", setGlobal("Node", TestNode)],
    ["Element", setGlobal("Element", TestElement)],
    ["HTMLElement", setGlobal("HTMLElement", TestElement)],
    ["SVGElement", setGlobal("SVGElement", TestSVGElement)],
    ["DocumentFragment", setGlobal("DocumentFragment", TestDocumentFragment)],
    ["localStorage", setGlobal("localStorage", storage)],
  ]);

  return {
    document: doc,
    localStorage: storage,
    objectUrls,
    createMountPoint(): TestElement {
      doc.body.innerHTML = "";
      const root = doc.createElement("div");
      root.id = "app";
      doc.body.appendChild(root);
      return root;
    },
    restore(): void {
      objectUrls.restore();
      for (const [name, prev] of savedDescriptors.entries()) {
        if (prev) {
          Object.defineProperty(globalThis, name, prev);
        } else {
          Reflect.deleteProperty(globalThis, name);
        }
      }
    },
  };
}

export async function flushAsync(
  turns = 6,
  tick?: () => Promise<void>,
): Promise<void> {
  for (let i = 0; i < turns; i += 1) {
    if (tick) {
      await tick();
    } else {
      await Promise.resolve();
    }
    await new Promise<void>((resolve) => {
      setTimeout(resolve, 0);
    });
  }
}
