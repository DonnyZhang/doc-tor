import{L as eu,w as ee,c as tu,f as Le,F as nu,n as ru,l as su,x as iu,k as aa,p as au,o as ou,y as uu,d as mt,z as cu,h as lu,_ as hu,C as fu,r as ci,S as du}from"./vendor-firebase-core-Dhkeola3.js";import{I as lt,R as hs,M as mu,g as pu,E as _u,X as gu,a as yu,b as Ur,W as qn,c as Eu,S as li}from"./vendor-firebase-firestore-deps-Eyf29Gj1.js";/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */let qt="13.5.0";function Tu(r){qt=r}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *//**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const pt=new eu("@firebase/firestore");function At(){return pt.logLevel}function T(r,...e){if(pt.logLevel<=Le.DEBUG){const t=e.map(fs);pt.debug(`Firestore (${qt}): ${r}`,...t)}}function qe(r,...e){if(pt.logLevel<=Le.ERROR){const t=e.map(fs);pt.error(`Firestore (${qt}): ${r}`,...t)}}function ve(r,...e){if(pt.logLevel<=Le.WARN){const t=e.map(fs);pt.warn(`Firestore (${qt}): ${r}`,...t)}}function fs(r){if(typeof r=="string")return r;try{return(function(t){return JSON.stringify(t)})(r)}catch{return r}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function v(r,e,t){let n="Unexpected state";typeof e=="string"?n=e:t=e,oa(r,n,t)}function oa(r,e,t){let n=`FIRESTORE (${qt}) INTERNAL ASSERTION FAILED: ${e} (ID: ${r.toString(16)})`;if(t!==void 0)try{n+=" CONTEXT: "+JSON.stringify(t)}catch{n+=" CONTEXT: "+t}throw qe(n),new Error(n)}function I(r,e,t,n){let s="Unexpected state";typeof t=="string"?s=t:n=t,r||oa(e,s,n)}function C(r,e){return r}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function wu(r){const e=typeof self<"u"&&(self.crypto||self.msCrypto),t=new Uint8Array(r);if(e&&typeof e.getRandomValues=="function")e.getRandomValues(t);else for(let n=0;n<r;n++)t[n]=Math.floor(256*Math.random());return t}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ds{static newId(){const e="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",t=62*Math.floor(4.129032258064516);let n="";for(;n.length<20;){const s=wu(40);for(let i=0;i<s.length;++i)n.length<20&&s[i]<t&&(n+=e.charAt(s[i]%62))}return n}}function N(r,e){return r<e?-1:r>e?1:0}function ln(r,e){const t=Math.min(r.length,e.length);for(let n=0;n<t;n++){const s=r.charAt(n),i=e.charAt(n);if(s!==i)return Fr(s)===Fr(i)?N(s,i):Fr(s)?1:-1}return N(r.length,e.length)}const Iu=55296,Vu=57343;function Fr(r){const e=r.charCodeAt(0);return e>=Iu&&e<=Vu}function Dt(r,e,t){return r.length===e.length&&r.every((n,s)=>t(n,e[s]))}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class B{constructor(e,t){this.comparator=e,this.root=t||te.EMPTY}insert(e,t){return new B(this.comparator,this.root.insert(e,t,this.comparator).copy(null,null,te.BLACK,null,null))}remove(e){return new B(this.comparator,this.root.remove(e,this.comparator).copy(null,null,te.BLACK,null,null))}get(e){let t=this.root;for(;!t.isEmpty();){const n=this.comparator(e,t.key);if(n===0)return t.value;n<0?t=t.left:n>0&&(t=t.right)}return null}indexOf(e){let t=0,n=this.root;for(;!n.isEmpty();){const s=this.comparator(e,n.key);if(s===0)return t+n.left.size;s<0?n=n.left:(t+=n.left.size+1,n=n.right)}return-1}isEmpty(){return this.root.isEmpty()}get size(){return this.root.size}minKey(){return this.root.minKey()}maxKey(){return this.root.maxKey()}inorderTraversal(e){return this.root.inorderTraversal(e)}forEach(e){this.inorderTraversal((t,n)=>(e(t,n),!1))}toString(){const e=[];return this.inorderTraversal((t,n)=>(e.push(`${t}:${n}`),!1)),`{${e.join(", ")}}`}reverseTraversal(e){return this.root.reverseTraversal(e)}getIterator(){return new $n(this.root,null,this.comparator,!1)}getIteratorFrom(e){return new $n(this.root,e,this.comparator,!1)}getReverseIterator(){return new $n(this.root,null,this.comparator,!0)}getReverseIteratorFrom(e){return new $n(this.root,e,this.comparator,!0)}}class $n{constructor(e,t,n,s){this.isReverse=s,this.nodeStack=[];let i=1;for(;!e.isEmpty();)if(i=t?n(e.key,t):1,t&&s&&(i*=-1),i<0)e=this.isReverse?e.left:e.right;else{if(i===0){this.nodeStack.push(e);break}this.nodeStack.push(e),e=this.isReverse?e.right:e.left}}getNext(){let e=this.nodeStack.pop();const t={key:e.key,value:e.value};if(this.isReverse)for(e=e.left;!e.isEmpty();)this.nodeStack.push(e),e=e.right;else for(e=e.right;!e.isEmpty();)this.nodeStack.push(e),e=e.left;return t}hasNext(){return this.nodeStack.length>0}peek(){if(this.nodeStack.length===0)return null;const e=this.nodeStack[this.nodeStack.length-1];return{key:e.key,value:e.value}}}class te{constructor(e,t,n,s,i){this.key=e,this.value=t,this.color=n??te.RED,this.left=s??te.EMPTY,this.right=i??te.EMPTY,this.size=this.left.size+1+this.right.size}copy(e,t,n,s,i){return new te(e??this.key,t??this.value,n??this.color,s??this.left,i??this.right)}isEmpty(){return!1}inorderTraversal(e){return this.left.inorderTraversal(e)||e(this.key,this.value)||this.right.inorderTraversal(e)}reverseTraversal(e){return this.right.reverseTraversal(e)||e(this.key,this.value)||this.left.reverseTraversal(e)}min(){return this.left.isEmpty()?this:this.left.min()}minKey(){return this.min().key}maxKey(){return this.right.isEmpty()?this.key:this.right.maxKey()}insert(e,t,n){let s=this;const i=n(e,s.key);return s=i<0?s.copy(null,null,null,s.left.insert(e,t,n),null):i===0?s.copy(null,t,null,null,null):s.copy(null,null,null,null,s.right.insert(e,t,n)),s.fixUp()}removeMin(){if(this.left.isEmpty())return te.EMPTY;let e=this;return e.left.isRed()||e.left.left.isRed()||(e=e.moveRedLeft()),e=e.copy(null,null,null,e.left.removeMin(),null),e.fixUp()}remove(e,t){let n,s=this;if(t(e,s.key)<0)s.left.isEmpty()||s.left.isRed()||s.left.left.isRed()||(s=s.moveRedLeft()),s=s.copy(null,null,null,s.left.remove(e,t),null);else{if(s.left.isRed()&&(s=s.rotateRight()),s.right.isEmpty()||s.right.isRed()||s.right.left.isRed()||(s=s.moveRedRight()),t(e,s.key)===0){if(s.right.isEmpty())return te.EMPTY;n=s.right.min(),s=s.copy(n.key,n.value,null,null,s.right.removeMin())}s=s.copy(null,null,null,null,s.right.remove(e,t))}return s.fixUp()}isRed(){return this.color}fixUp(){let e=this;return e.right.isRed()&&!e.left.isRed()&&(e=e.rotateLeft()),e.left.isRed()&&e.left.left.isRed()&&(e=e.rotateRight()),e.left.isRed()&&e.right.isRed()&&(e=e.colorFlip()),e}moveRedLeft(){let e=this.colorFlip();return e.right.left.isRed()&&(e=e.copy(null,null,null,null,e.right.rotateRight()),e=e.rotateLeft(),e=e.colorFlip()),e}moveRedRight(){let e=this.colorFlip();return e.left.left.isRed()&&(e=e.rotateRight(),e=e.colorFlip()),e}rotateLeft(){const e=this.copy(null,null,te.RED,null,this.right.left);return this.right.copy(null,null,this.color,e,null)}rotateRight(){const e=this.copy(null,null,te.RED,this.left.right,null);return this.left.copy(null,null,this.color,null,e)}colorFlip(){const e=this.left.copy(null,null,!this.left.color,null,null),t=this.right.copy(null,null,!this.right.color,null,null);return this.copy(null,null,!this.color,e,t)}checkMaxDepth(){const e=this.check();return Math.pow(2,e)<=this.size+1}check(){if(this.isRed()&&this.left.isRed())throw v(43730,{key:this.key,value:this.value});if(this.right.isRed())throw v(14113,{key:this.key,value:this.value});const e=this.left.check();if(e!==this.right.check())throw v(27949);return e+(this.isRed()?0:1)}}te.EMPTY=null,te.RED=!0,te.BLACK=!1;te.EMPTY=new class{constructor(){this.size=0}get key(){throw v(57766)}get value(){throw v(16141)}get color(){throw v(16727)}get left(){throw v(29726)}get right(){throw v(36894)}copy(e,t,n,s,i){return this}insert(e,t,n){return new te(e,t)}remove(e,t){return this}isEmpty(){return!0}inorderTraversal(e){return!1}reverseTraversal(e){return!1}minKey(){return null}maxKey(){return null}isRed(){return!1}checkMaxDepth(){return!0}check(){return 0}};/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class G{constructor(e){this.comparator=e,this.data=new B(this.comparator)}has(e){return this.data.get(e)!==null}first(){return this.data.minKey()}last(){return this.data.maxKey()}get size(){return this.data.size}indexOf(e){return this.data.indexOf(e)}forEach(e){this.data.inorderTraversal((t,n)=>(e(t),!1))}forEachInRange(e,t){const n=this.data.getIteratorFrom(e[0]);for(;n.hasNext();){const s=n.getNext();if(this.comparator(s.key,e[1])>=0)return;t(s.key)}}forEachWhile(e,t){let n;for(n=t!==void 0?this.data.getIteratorFrom(t):this.data.getIterator();n.hasNext();)if(!e(n.getNext().key))return}firstAfterOrEqual(e){const t=this.data.getIteratorFrom(e);return t.hasNext()?t.getNext().key:null}getIterator(){return new hi(this.data.getIterator())}getIteratorFrom(e){return new hi(this.data.getIteratorFrom(e))}add(e){return this.copy(this.data.remove(e).insert(e,!0))}delete(e){return this.has(e)?this.copy(this.data.remove(e)):this}isEmpty(){return this.data.isEmpty()}unionWith(e){let t=this;return t.size<e.size&&(t=e,e=this),e.forEach(n=>{t=t.add(n)}),t}isEqual(e){if(!(e instanceof G)||this.size!==e.size)return!1;const t=this.data.getIterator(),n=e.data.getIterator();for(;t.hasNext();){const s=t.getNext().key,i=n.getNext().key;if(this.comparator(s,i)!==0)return!1}return!0}toArray(){const e=[];return this.forEach(t=>{e.push(t)}),e}toString(){const e=[];return this.forEach(t=>e.push(t)),"SortedSet("+e.toString()+")"}copy(e){const t=new G(this.comparator);return t.data=e,t}}class hi{constructor(e){this.iter=e}getNext(){return this.iter.getNext().key}hasNext(){return this.iter.hasNext()}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const g={OK:"ok",CANCELLED:"cancelled",UNKNOWN:"unknown",INVALID_ARGUMENT:"invalid-argument",DEADLINE_EXCEEDED:"deadline-exceeded",NOT_FOUND:"not-found",ALREADY_EXISTS:"already-exists",PERMISSION_DENIED:"permission-denied",UNAUTHENTICATED:"unauthenticated",RESOURCE_EXHAUSTED:"resource-exhausted",FAILED_PRECONDITION:"failed-precondition",ABORTED:"aborted",OUT_OF_RANGE:"out-of-range",UNIMPLEMENTED:"unimplemented",INTERNAL:"internal",UNAVAILABLE:"unavailable",DATA_LOSS:"data-loss"};class w extends nu{constructor(e,t){super(e,t),this.code=e,this.message=t,this.toString=()=>`${this.name}: [code=${this.code}]: ${this.message}`}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const kt="__name__";class Re{constructor(e,t,n){t===void 0?t=0:t>e.length&&v(637,{offset:t,range:e.length}),n===void 0?n=e.length-t:n>e.length-t&&v(1746,{length:n,range:e.length-t}),this.segments=e,this.offset=t,this.len=n}get length(){return this.len}isEqual(e){return Re.comparator(this,e)===0}child(e){const t=this.segments.slice(this.offset,this.limit());return e instanceof Re?e.forEach(n=>{t.push(n)}):t.push(e),this.construct(t)}limit(){return this.offset+this.length}popFirst(e){return e=e===void 0?1:e,this.construct(this.segments,this.offset+e,this.length-e)}popLast(){return this.construct(this.segments,this.offset,this.length-1)}firstSegment(){return this.segments[this.offset]}lastSegment(){return this.get(this.length-1)}get(e){return this.segments[this.offset+e]}isEmpty(){return this.length===0}isPrefixOf(e){if(e.length<this.length)return!1;for(let t=0;t<this.length;t++)if(this.get(t)!==e.get(t))return!1;return!0}isImmediateParentOf(e){if(this.length+1!==e.length)return!1;for(let t=0;t<this.length;t++)if(this.get(t)!==e.get(t))return!1;return!0}forEach(e){for(let t=this.offset,n=this.limit();t<n;t++)e(this.segments[t])}toArray(){return this.segments.slice(this.offset,this.limit())}static comparator(e,t){const n=Math.min(e.length,t.length);for(let s=0;s<n;s++){const i=Re.compareSegments(e.get(s),t.get(s));if(i!==0)return i}return N(e.length,t.length)}static compareSegments(e,t){const n=Re.isNumericId(e),s=Re.isNumericId(t);return n&&!s?-1:!n&&s?1:n&&s?Re.extractNumericId(e).compare(Re.extractNumericId(t)):ln(e,t)}static isNumericId(e){return e.startsWith("__id")&&e.endsWith("__")}static extractNumericId(e){return lt.fromString(e.substring(4,e.length-2))}}class U extends Re{construct(e,t,n){return new U(e,t,n)}canonicalString(){return this.toArray().join("/")}toString(){return this.canonicalString()}toStringWithLeadingSlash(){return`/${this.canonicalString()}`}toUriEncodedString(){return this.toArray().map(encodeURIComponent).join("/")}static fromString(...e){const t=[];for(const n of e){if(n.indexOf("//")>=0)throw new w(g.INVALID_ARGUMENT,`Invalid segment (${n}). Paths must not contain // in them.`);t.push(...n.split("/").filter(s=>s.length>0))}return new U(t)}static emptyPath(){return new U([])}}const vu=/^[_a-zA-Z][_a-zA-Z0-9]*$/;let Ee=class Rt extends Re{construct(e,t,n){return new Rt(e,t,n)}static isValidIdentifier(e){return vu.test(e)}canonicalString(){return this.toArray().map(e=>(e=e.replace(/\\/g,"\\\\").replace(/`/g,"\\`"),Rt.isValidIdentifier(e)||(e="`"+e+"`"),e)).join(".")}toString(){return this.canonicalString()}isKeyField(){return this.length===1&&this.get(0)===kt}static keyField(){return new Rt([kt])}static fromServerFormat(e){const t=[];let n="",s=0;const i=()=>{if(n.length===0)throw new w(g.INVALID_ARGUMENT,`Invalid field path (${e}). Paths must not be empty, begin with '.', end with '.', or contain '..'`);t.push(n),n=""};let a=!1;for(;s<e.length;){const o=e[s];if(o==="\\"){if(s+1===e.length)throw new w(g.INVALID_ARGUMENT,"Path has trailing escape character: "+e);const u=e[s+1];if(u!=="\\"&&u!=="."&&u!=="`")throw new w(g.INVALID_ARGUMENT,"Path has invalid escape sequence: "+e);n+=u,s+=2}else o==="`"?(a=!a,s++):o!=="."||a?(n+=o,s++):(i(),s++)}if(i(),a)throw new w(g.INVALID_ARGUMENT,"Unterminated ` in path: "+e);return new Rt(t)}static emptyPath(){return new Rt([])}};/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ge{constructor(e){this.fields=e,e.sort(Ee.comparator)}static empty(){return new ge([])}unionWith(e){let t=new G(Ee.comparator);for(const n of this.fields)t=t.add(n);for(const n of e)t=t.add(n);return new ge(t.toArray())}covers(e){for(const t of this.fields)if(t.isPrefixOf(e))return!0;return!1}isEqual(e){return Dt(this.fields,e.fields,(t,n)=>t.isEqual(n))}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function _t(r){let e=0;for(const t in r)Object.prototype.hasOwnProperty.call(r,t)&&e++;return e}function it(r,e){for(const t in r)Object.prototype.hasOwnProperty.call(r,t)&&e(t,r[t])}function Au(r,e){const t=[];for(const n in r)Object.prototype.hasOwnProperty.call(r,n)&&t.push(e(r[n],n,r));return t}function ua(r){for(const e in r)if(Object.prototype.hasOwnProperty.call(r,e))return!1;return!0}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class A{constructor(e){this.path=e}static fromPath(e){return new A(U.fromString(e))}static fromName(e){return new A(U.fromString(e).popFirst(5))}static empty(){return new A(U.emptyPath())}get collectionGroup(){return this.path.popLast().lastSegment()}hasCollectionId(e){return this.path.length>=2&&this.path.get(this.path.length-2)===e}getCollectionGroup(){return this.path.get(this.path.length-2)}getCollectionPath(){return this.path.popLast()}isEqual(e){return e!==null&&U.comparator(this.path,e.path)===0}toString(){return this.path.toString()}static comparator(e,t){return U.comparator(e.path,t.path)}static isDocumentKey(e){return e.length%2==0}static fromSegments(e){return new A(new U(e.slice()))}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function Ru(r,e,t){if(!t)throw new w(g.INVALID_ARGUMENT,`Function ${r}() cannot be called with an empty ${e}.`)}function Pu(r,e,t,n){if(e===!0&&n===!0)throw new w(g.INVALID_ARGUMENT,`${r} and ${t} cannot be used together.`)}function fi(r){if(!A.isDocumentKey(r))throw new w(g.INVALID_ARGUMENT,`Invalid document reference. Document references must have an even number of segments, but ${r} has ${r.length}.`)}function Cn(r){return typeof r=="object"&&r!==null&&(Object.getPrototypeOf(r)===Object.prototype||Object.getPrototypeOf(r)===null)}function ms(r){if(r===void 0)return"undefined";if(r===null)return"null";if(typeof r=="string")return r.length>20&&(r=`${r.substring(0,20)}...`),JSON.stringify(r);if(typeof r=="number"||typeof r=="boolean")return""+r;if(typeof r=="object"){if(r instanceof Array)return"an array";{const e=(function(n){return n.constructor?n.constructor.name:null})(r);return e?`a custom ${e} object`:"an object"}}return typeof r=="function"?"a function":v(12329,{type:typeof r})}function gt(r,e){if("_delegate"in r&&(r=r._delegate),!(r instanceof e)){if(e.name===r.constructor.name)throw new w(g.INVALID_ARGUMENT,"Type does not match the expected instance. Did you pass a reference from a different Firestore SDK?");{const t=ms(r);throw new w(g.INVALID_ARGUMENT,`Expected type '${e.name}', but it was: ${t}`)}}return r}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function z(r,e){const t={typeString:r};return e&&(t.value=e),t}function Nn(r,e){if(!Cn(r))throw new w(g.INVALID_ARGUMENT,"JSON must be an object");let t;for(const n in e)if(e[n]){const s=e[n].typeString,i="value"in e[n]?{value:e[n].value}:void 0,a=e[n].optional;if(!(n in r)){if(a)continue;t=`JSON missing required field: '${n}'`;break}const o=r[n];if(s&&typeof o!==s){t=`JSON field '${n}' must be a ${s}.`;break}if(i!==void 0&&o!==i.value){t=`Expected '${n}' field to equal '${i.value}'`;break}}if(t)throw new w(g.INVALID_ARGUMENT,t);return!0}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const di=-62135596800,mi=1e6;class L{static now(){return L.fromMillis(Date.now())}static fromDate(e){return L.fromMillis(e.getTime())}static fromMillis(e){const t=Math.floor(e/1e3),n=Math.floor((e-1e3*t)*mi);return new L(t,n)}static fromInstant(e){if(!e||typeof e.i!="bigint")throw new w(g.INVALID_ARGUMENT,"Invalid Temporal.Instant object provided.");return L._fromEpochNanoseconds(e.i)}static _fromEpochNanoseconds(e){let t,n;if(e>=0n)t=Number(e/1000000000n),n=Number(e%1000000000n);else{const s=e%1000000000n;s===0n?(t=Number(e/1000000000n),n=0):(t=Number(e/1000000000n-1n),n=Number(s+1000000000n))}return new L(t,n)}constructor(e,t){if(this.seconds=e,this.nanoseconds=t,t<0)throw new w(g.INVALID_ARGUMENT,"Timestamp nanoseconds out of range: "+t);if(t>=1e9)throw new w(g.INVALID_ARGUMENT,"Timestamp nanoseconds out of range: "+t);if(e<di)throw new w(g.INVALID_ARGUMENT,"Timestamp seconds out of range: "+e);if(e>=253402300800)throw new w(g.INVALID_ARGUMENT,"Timestamp seconds out of range: "+e)}toDate(){return new Date(this.toMillis())}toMillis(){return 1e3*this.seconds+this.nanoseconds/mi}toInstant(){if(typeof Temporal>"u"||!Temporal.Instant)throw new w(g.FAILED_PRECONDITION,"The Temporal object is not available in the current environment.");const e=1000000000n*BigInt(this.seconds)+BigInt(this.nanoseconds);return Temporal.Instant.__PRIVATE_fromEpochNanoseconds(e)}_compareTo(e){return this.seconds===e.seconds?N(this.nanoseconds,e.nanoseconds):N(this.seconds,e.seconds)}isEqual(e){return e.seconds===this.seconds&&e.nanoseconds===this.nanoseconds}toString(){return"Timestamp(seconds="+this.seconds+", nanoseconds="+this.nanoseconds+")"}toJSON(){return{type:L._jsonSchemaVersion,seconds:this.seconds,nanoseconds:this.nanoseconds}}static fromJSON(e){if(Nn(e,L._jsonSchema))return new L(e.seconds,e.nanoseconds)}valueOf(){const e=this.seconds-di;return String(e).padStart(12,"0")+"."+String(this.nanoseconds).padStart(9,"0")}}L._jsonSchemaVersion="firestore/timestamp/1.0",L._jsonSchema={type:z("string",L._jsonSchemaVersion),seconds:z("number"),nanoseconds:z("number")};/**
 * @license
 * Copyright 2023 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ca extends Error{constructor(){super(...arguments),this.name="Base64DecodeError"}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class q{constructor(e){this.binaryString=e}static fromBase64String(e){const t=(function(s){try{return atob(s)}catch(i){throw typeof DOMException<"u"&&i instanceof DOMException?new ca("Invalid base64 string: "+i):i}})(e);return new q(t)}static fromUint8Array(e){const t=(function(s){let i="";for(let a=0;a<s.length;++a)i+=String.fromCharCode(s[a]);return i})(e);return new q(t)}[Symbol.iterator](){let e=0;return{next:()=>e<this.binaryString.length?{value:this.binaryString.charCodeAt(e++),done:!1}:{value:void 0,done:!0}}}toBase64(){return(function(t){return btoa(t)})(this.binaryString)}toUint8Array(){return(function(t){const n=new Uint8Array(t.length);for(let s=0;s<t.length;s++)n[s]=t.charCodeAt(s);return n})(this.binaryString)}approximateByteSize(){return 2*this.binaryString.length}compareTo(e){return N(this.binaryString,e.binaryString)}isEqual(e){return this.binaryString===e.binaryString}}q.EMPTY_BYTE_STRING=new q("");const bu=new RegExp(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.(\d+))?Z$/);function Ye(r){if(I(!!r,39018),typeof r=="string"){let e=0;const t=bu.exec(r);if(I(!!t,46558,{timestamp:r}),t[1]){let s=t[1];s=(s+"000000000").substr(0,9),e=Number(s)}const n=new Date(r);return{seconds:Math.floor(n.getTime()/1e3),nanos:e}}return{seconds:$(r.seconds),nanos:$(r.nanos)}}function $(r){return typeof r=="number"?r:typeof r=="string"?Number(r):0}function yt(r){return typeof r=="string"?q.fromBase64String(r):q.fromUint8Array(r)}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const la="server_timestamp",ha="__type__",fa="__previous_value__",da="__local_write_time__";function ps(r){var t,n;return((n=(((t=r==null?void 0:r.mapValue)==null?void 0:t.fields)||{})[ha])==null?void 0:n.stringValue)===la}function Dn(r){const e=r.mapValue.fields[fa];return ps(e)?Dn(e):e}function Mt(r){const e=Ye(r.mapValue.fields[da].timestampValue);return new L(e.seconds,e.nanos)}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class xu{constructor(e,t,n,s,i,a,o,u,c,l,h,d,_){this.databaseId=e,this.appId=t,this.persistenceKey=n,this.host=s,this.ssl=i,this.forceLongPolling=a,this.autoDetectLongPolling=o,this.longPollingOptions=u,this.useFetchStreams=c,this.isUsingEmulator=l,this.apiKey=h,this._customHeaders=d,this.grpcFlowControlWindow=_}}const Zn="(default)";class hn{constructor(e,t){this.projectId=e,this.database=t||Zn}static empty(){return new hn("","")}get isDefaultDatabase(){return this.database===Zn}isEqual(e){return e instanceof hn&&e.projectId===this.projectId&&e.database===this.database}}function Su(r,e){if(!Object.prototype.hasOwnProperty.apply(r.options,["projectId"]))throw new w(g.INVALID_ARGUMENT,'"projectId" not provided in firebase.initializeApp.');return new hn(r.options.projectId,e)}/**
 * Copyright 2021 M.Vokhmentsev
 *
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class R{constructor(){this.exponent=0,this.u=0n,this.l=0n,this.h=new Array(4).fill(0n),this.T=new Array(6).fill(0n),this.P=new Array(6).fill(0n),this.I=new Array(6).fill(0n),this.R=new Array(12).fill(0n)}static A(e,t){let n=new R;return n.parse(e,t),n}parse(e,t){t+=e.length-1,this.exponent=0,this.u=0n,this.l=0n;let n=this.I,s=this.V(e,n);if(s==0&&this.isEmpty(n)||(t+=s)<R.m)return;if(t>R.p)return void(this.exponent=Number(R.S));let i=this.v(t,n);this.D(t,i,n)}V(e,t){for(let i=0;i<6;i++)t[i]=0n;let n=0;for(;n<e.length&&e[n]==0;)n+=1;if(n==e.length)return 0;let s=-n;if(e.length-n>R.C){let i=e[R.C]>=5,a=new Array(R.C).fill(0);for(let o=0;o<R.C;o++)a[o]=e[o+n];i&&(s+=this.F(a)),e=a,n=0}for(let i=e.length-1;i>=n;i--)t[0]|=BigInt(e[i])<<32n,this.O(t);return s}O(e){let t=e.length;for(let n=0;n<t;n++){let s=e[n]%10n;e[n]=e[n]/10n,n+1<t&&(e[n+1]+=s<<32n)}}isEmpty(e){for(let t=0;t<e.length;t++)if(e[t]!=0n)return!1;return!0}F(e){for(let t=e.length-1;t>=0;t--){if(e[t]!=9)return e[t]=e[t]+1,0;e[t]=0}return e[0]=1,1}v(e,t){let n=t[0]<<31n|t[1]>>1n,s=Number(n)/R.M;return Math.floor(Number(e)*R.N+this.log2(s))}log2(e){return R.B*Math.log(e)}D(e,t,n){let s=this.h;this.L(-t,s);let i=this.R;this.$(n,s,i),this.U(i),BigInt(s[0])!=BigInt(-e)&&this.U(i),t+=this.k(i),(t+=R.q)<=0||(t+=this.K(i),BigInt(t)>=R.S?this.exponent=Number(R.S):(this.exponent=Number(t),this.u=(i[0]<<32n)+i[1]&0xffffffffffffffffn,this.l=(i[2]<<32n)+i[3]&0xffffffffffffffffn))}L(e,t){if(e==0)return void this.W(R.G[0],t);let n=R.G;e<0&&(e=-e,n=R.j);let s=R.H,i=32,a=!0;for(;e>0;)e>=s&&(a?(this.W(n[i],t),a=!1):this.J(t,n[i],t),e-=s),i-=1,s*=.5}W(e,t){for(let n=0;n<t.length;n++)t[n]=e[n]}J(e,t,n){this.Y(e,t,this.R);let s=this.Z(this.R);this.X(this.R,n),n[0]=e[0]+t[0]+BigInt(s)}Y(e,t,n){for(let s=0;s<n.length;s++)n[s]=0n;this.ee(e,this.T),this.ee(t,this.P);for(let s=5;s>=0;s--)for(let i=5;i>=0;i--){let a=this.T[s]*this.P[i];n[i+s+1]=n[i+s+1]+(a&R.te)&0xffffffffffffffffn,n[i+s]=n[i+s]+(a>>32n)&0xffffffffffffffffn}for(let s=11;s>=1;s--)n[s-1]=n[s-1]+(n[s]>>32n)&0xffffffffffffffffn,n[s]&=R.te}Z(e){let t=0;for(;this.ne(e);)this.U(e),t-=1;return t}ne(e){if(e[0]<0x19999999n)return!0;if(e[0]>0x19999999n)return!1;for(let t=1;t<e.length;t++){if(e[t]<0x99999999n)return!0;if(e[t]>0x99999999n)return!1}return!1}$(e,t,n){for(let a=0;a<n.length;a++)n[a]=0n;let s=this.P;this.ee(t,s);let i=e.length;for(let a=i-1;a>=0;a--)for(let o=i-1;o>=0;o--){let u=e[a]*s[o];n[o+a+1]=n[o+a+1]+(u&R.te)&0xffffffffffffffffn,n[o+a]=n[o+a]+(u>>32n)&0xffffffffffffffffn}for(let a=11;a>=1;a--)n[a-1]=n[a-1]+(n[a]>>32n)&0xffffffffffffffffn,n[a]&=R.te}U(e){let t=e.length-1;e[0]&=R.te,e[t]*=10n;for(let n=t-1;n>=0;n--)e[n]=10n*e[n]+(e[n+1]>>32n)&0xffffffffffffffffn,e[n+1]&=R.te}k(e){let t=31-R.re(e[0]);return t!=0&&this.ie(e,t),t}K(e){return this.se(e,5,100n),this.se(e,4,0x80000000n),(e[0]&R._e<<1n)!=0n?(this.ie(e,1),1):0}X(e,t){t[1]=(e[0]<<32n)+e[1],t[2]=(e[2]<<32n)+e[3],t[3]=(e[4]<<32n)+e[5]}ee(e,t){t[0]=e[1]>>32n,t[1]=e[1]&R.te,t[2]=e[2]>>32n,t[3]=e[2]&R.te,t[4]=e[3]>>32n,t[5]=e[3]&R.te}ie(e,t){let n=e.length-1,s=BigInt(32-Math.abs(t));if(t>0){let i=BigInt(t);for(let a=n+1-1;a>=1;a--)e[a]=e[a]>>i|e[a-1]<<s&R.te;e[0]=e[0]>>i}else if(t<0){let i=BigInt(-t);e[0]=0xffffffffffffffffn&(e[0]<<i|e[1]>>s);for(let a=1;a<n;a++)e[a]=0xffffffffffffffffn&(e[a]<<i&R.te|e[a+1]>>s);e[n]=e[n]<<i&R.te}}se(e,t,n){let s=t;e[s]=e[s]+n&0xffffffffffffffffn;for(let i=s+1-1;i>=1&&(e[i]&R._e)!=0n;i--)e[i]&=R.te,e[i-1]+=1n}static re(e){let t=Number(e>>32n);return t==0?32+Math.clz32(Number(BigInt.asUintN(32,e))):Math.clz32(t)}}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */var Y,St,Wr,Wn,Qn,Jt;R.C=59,R.p=646456993,R.m=-646457032,R.M=0xccccccccccccd00,R.oe=0x8000000000000000n,R.H=2147483648,R.te=0x00000000ffffffffn,R._e=0xffffffff00000000n,R.N=Math.log(10)/Math.log(2),R.B=1/Math.log(2),R.q=2147483647,R.S=0xffffffffn,R.G=[[1n,0x1999999999999999n,0x9999999999999999n,0x999999999999999an],[1n,0x3333333333333333n,0x3333333333333333n,0x3333333333333334n],[1n,0x6666666666666666n,0x6666666666666666n,0x6666666666666667n],[2n,0x28f5c28f5c28f5c2n,0x8f5c28f5c28f5c28n,0xf5c28f5c28f5c290n],[3n,0x4189374bc6a7ef9dn,0xb22d0e5604189374n,0xbc6a7ef9db22d0e6n],[5n,0xa7c5ac471b478423n,0x0fcf80dc33721d53n,0xcddd6e04c0592104n],[10n,0x6df37f675ef6eadfn,0x5ab9a2072d44268dn,0x97df837e6748956en],[20n,0x2f394219248446ban,0xa23d2ec729af3d61n,0x0607aa0167dd94cbn],[39n,0x571cbec554b60dbbn,0xd5f64baf0506840dn,0x451db70d5904029bn],[78n,0x1da48ce468e7c702n,0x6520247d3556476dn,0x1469caf6db224cfan],[155n,0x2252f0e5b39769dcn,0x9ae2eea30ca3ade0n,0xeeaa3c08dfe84e30n],[309n,0x2e055c9a3f6ba793n,0x16583a816eb60a59n,0x22c4b0826cf1ebf7n],[617n,0x52bb45e9cf23f17fn,0x7688c07606e50364n,0xb34479aa9d449a57n],[1234n,0x1abc81c8ff5f846cn,0x8f5e3c9853e38c97n,0x45060097f3bf9296n],[2467n,0x1bec53b510daa7b4n,0x48369ed77dbb0eb1n,0x3b05587b2187b41en],[4933n,0x1e75063a5ba91326n,0x8abfb8e460016ae3n,0x28008702d29e8a3cn],[9865n,0x243c5d8bb5c5fa55n,0x40c6d248c5881915n,0x4c0fd99fd5befc22n],[19729n,0x334a5570c3f4ef3cn,0xa13c36c43f979c90n,0xda7ac473555fb7a8n],[39457n,0x66c304445dd98f3bn,0xa8c293a20e47a41bn,0x4c5b03dc12604964n],[78914n,0x293ffbf5fb028cc4n,0x89d3e5ff44238406n,0x369a339e1bfe8c9bn],[157827n,0x427792fbb68e5d20n,0x7b297cd9fc154b62n,0xf09142114aa9a20cn],[315653n,0xac92bc65ad5c08fcn,0x00beeb115a566c19n,0x4ba882d8a4622437n],[631306n,0x745581440f92e80en,0x4da822cf7f896f41n,0x509d598678164ecdn],[1262612n,0x34dd99b4c69523a5n,0x64bc2e8f0d8b1044n,0xb03b1c96da5dd349n],[2525223n,0x6d2bbea9d6d25a08n,0xa0a4606a88e96b70n,0x182063bbc2fe8520n],[5050446n,0x2e8e47d63bfdd6e3n,0x2b55fa8976eaa3e9n,0x1a6b9d3086412a73n],[10100891n,0x54aa68efa1d719dfn,0xd8505806612c5c8fn,0xad068837fee8b43an],[20201782n,0x1c00464ccb7bae77n,0x9e3877784c77982cn,0xd94af3b61717404fn],[40403563n,0x1ea099c8be2b6cd0n,0x8bfb6d539fa50466n,0x6d3bc37e69a84218n],[80807125n,0x24a457f466ce8d18n,0xf2c8f3b81bc6bb59n,0xa78c757692e02d49n],[161614249n,0x347256677aba6b53n,0x3fbf90d30611a67cn,0x1e039d87e0bdb32bn],[323228497n,0x6b727daf0fd3432an,0x71f71121f9e4200fn,0x8fcd9942d486c10cn],[646456994n,0x2d18e84484d91f78n,0x4079bfe7829dec6fn,0x21551643e365abc6n]],R.j=[[1n,0x1999999999999999n,0x9999999999999999n,0x999999999999999an],[0n,0x8000000000000000n,0x0000000000000000n,0x0000000000000000n],[0n,0x4000000000000000n,0x0000000000000000n,0x0000000000000001n],[-1n,0xa000000000000000n,0x0000000000000000n,0x0000000000000000n],[-2n,0x6400000000000000n,0x0000000000000000n,0x0000000000000000n],[-4n,0x2710000000000000n,0x0000000000000000n,0x0000000000000001n],[-9n,0x3b9aca0000000000n,0x0000000000000000n,0x0000000000000001n],[-19n,0x8ac7230489e80000n,0x0000000000000000n,0x0000000000000000n],[-38n,0x4b3b4ca85a86c47an,0x098a224000000000n,0x0000000000000001n],[-77n,0xdd15fe86affad912n,0x49ef0eb713f39eben,0xaa987b6e6fd2a002n],[-154n,0xbeeefb584aff8603n,0xaafb550ffacfd8fan,0x5ca47e4f88d45371n],[-308n,0x8e679c2f5e44ff8fn,0x570f09eaa7ea7648n,0x5961db50c6d2b888n],[-616n,0x4f371b3399fc2ab0n,0x8170041c9feb05aan,0xc7c343447c75bcf6n],[-1233n,0xf51e928179013fd3n,0xde4bd12cde4d985cn,0x4a573ca6f94bff14n],[-2466n,0xeab388127bccaff7n,0x1667639142b9fbaen,0x775ec9995e1039fbn],[-4932n,0xd72cb2a95c7ef6ccn,0xe81bf1e825ba7515n,0xc2feb521d6cb5dcdn],[-9864n,0xb4dc1be6604502dcn,0xd491079b8eef6535n,0x578d3965d24de84dn],[-19728n,0x7fc6447bee60ea43n,0x2548da5c8b125b27n,0x5f42d1142f41d349n],[-39456n,0x3fc65180f88af8fbn,0x6a6915f383349413n,0x063c3708b6ceb291n],[-78913n,0x9ee0197c8dcd55bfn,0x2b2b9b942c38f4a2n,0x0f8ba634e9c706aen],[-157826n,0x629963a25b8b2d79n,0xd00b9d2286f70876n,0xe97004700c3644fcn],[-315652n,0x25f9cc308ceef4f3n,0x40f19543911a4546n,0xa2cd389452cfc366n],[-631305n,0x385597b0d47e76b8n,0x1b9f67e103bf2329n,0xc3119848595985f7n],[-1262611n,0x7bf795d276c12f66n,0x66a61d62a446659an,0xa1a4d73bebf093d5n],[-2525222n,0x3c07d96ab1ed7799n,0xcb7355c22cc05ac0n,0x4ffc0ab73b1f6a49n],[-5050445n,0x8cc4cd8c3edefb9an,0x6c8ff86a90a97e0cn,0x166cfddbf98b71bfn],[-10100890n,0x4d67d81cc88e1228n,0x1d7cfb06666b79b3n,0x7b916728aaa4e70dn],[-20201781n,0xea0c55494e7a552dn,0xb88cb9484bb86c61n,0x8d44893c610bb7dfn],[-40403562n,0xd5fa8c821ec0c24an,0xa80e46e764e0f8b0n,0xa7276bfa432fac7en],[-80807124n,0xb2dae307426f6791n,0xc970b82f58b12918n,0x0472592f7f39190en],[-161614248n,0x7cf51edd8a15f1c9n,0x656dab3498f8e697n,0x12daa2a80e53c807n],[-323228496n,0x3cfe609ab5883c50n,0xbec8b5d22b198871n,0xe18477703b4622b4n],[-646456993n,0x9152447b9d7cda9an,0x3b4d3f6110d77aadn,0xfa81bad1c394adb4n]];class V{constructor(e,t,n,s){this.negative=e,this.ae=t,this.u=n,this.l=s}exponent(){return this.ae-R.q}ue(){return this.ae===0&&this.u===0n&&this.l===0n}ce(){return this.ae===ee(V,Y,"f",St)&&this.u===0n&&this.l===0n}isNaN(){return this.ae===ee(V,Y,"f",St)&&!(this.u===0n&&this.l===0n)}compareTo(e){if(this.isNaN())return e.isNaN()?0:1;if(e.isNaN())return-1;let t,n;if(this.negative){if(!e.negative)return-1;t=1,n=-1}else{if(e.negative)return 1;t=-1,n=1}return this.ae<e.ae?t:this.ae>e.ae?n:this.u<e.u?t:this.u>e.u?n:this.l<e.l?t:this.l>e.l?n:0}debug(){return(this.negative?"+":"-")+ee(V,Y,"m",Wr).call(V,this.u)+ee(V,Y,"m",Wr).call(V,this.l)+"*2^"+this.exponent()}static fromNumber(e){if(isNaN(e))return V.NaN;if(!isFinite(e))return e<0?V.le:V.Ee;if(e===0)return Math.sign(1/e)>0?V.he:V.Te;const t=new DataView(new ArrayBuffer(8));t.setFloat64(0,e);const n=t.getBigUint64(0);let s=BigInt.asUintN(64,n<<12n),i=2047&Number(n>>52n);if(i===0){const a=R.re(s);s=a<63?s<<BigInt(a+1):0n,i=-a}return new V(e<0,ee(V,Y,"m",Jt).call(V,i-1023),s,0n)}static fromString(e){if(e==="NaN")return V.NaN;if(e==="-Infinity")return V.le;if(e==="Infinity"||e==="+Infinity")return V.Ee;const t=new Array(e.length).fill(0);let n=0,s=0,i=0,a=!1;for(e[n]==="-"?(a=!0,n++):e[n]==="+"&&n++;ee(V,Y,"m",Wn).call(V,e,n);)t[s++]=ee(V,Y,"m",Qn).call(V,e,n++);if(e[n]==="."){const u=++n;for(;ee(V,Y,"m",Wn).call(V,e,n);)t[s++]=ee(V,Y,"m",Qn).call(V,e,n++);i=u-n}if(e[n]==="e"||e[n]==="E"){let u=0;n++;let c=1;e[n]==="-"?(c=-1,n++):e[n]==="+"&&n++;const l=n;for(;ee(V,Y,"m",Wn).call(V,e,n);)if(u=10*u+ee(V,Y,"m",Qn).call(V,e,n++),n-l>9)throw new Error("Exponent too large "+e);if(n===l)throw new Error("Invalid number "+e);i+=u*c}if(s===0||n!==e.length)throw new Error("Invalid number "+e);const o=R.A(t.slice(0,s),i);return new V(a,o.exponent,o.u,o.l)}}Y=V,Wr=function(e){return e.toString(16).padStart(16,"0")},Wn=function(e,t){const n=e.codePointAt(t);return n!==void 0&&n>=48&&n<=57},Qn=function(e,t){return e.codePointAt(t)-48},Jt=function(e){return e+R.q},St={value:Number(R.S)},V.he=new V(!1,0,0n,0n),V.Te=new V(!0,0,0n,0n),V.NaN=new V(!1,ee(V,Y,"f",St),1n<<63n,0n),V.le=new V(!0,ee(V,Y,"f",St),0n,0n),V.Ee=new V(!1,ee(V,Y,"f",St),0n,0n),new V(!0,ee(V,Y,"m",Jt).call(V,63),0n,0n),new V(!1,ee(V,Y,"m",Jt).call(V,0),0n,0n),new V(!0,ee(V,Y,"m",Jt).call(V,0),0n,0n);/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const _s=-1;function _r(r){return r==null}function fn(r){return r===0&&1/r==-1/0}function Cu(r){return typeof r=="number"&&Number.isInteger(r)&&!fn(r)&&r<=Number.MAX_SAFE_INTEGER&&r>=Number.MIN_SAFE_INTEGER}function ma(r){return typeof r=="string"}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const gs="__type__",ys="__vector__",dn="value",Nu="server_timestamp",pa="__min__",Es="__max__",Ge="__regex__",er="pattern",tr="options",mn="__oid__",Tt="__int__",Je="__decimal128__",ct="__request_timestamp__",nr="seconds",rr="increment",gr="__binary__",Lt={nullValue:"NULL_VALUE"},zn={mapValue:{}};var F,we;(we=F||(F={})).Pe="regexValue",we.Ie="bsonObjectIdValue",we.Re="int32Value",we.Ae="decimal128Value",we.Ve="bsonTimestampValue",we.de="bsonBinaryValue",we.fe="minKeyValue",we.me="maxKeyValue",we.pe="maxValue",we.ge="vectorValue",we.ye="serverTimestampValue",we.we="regularMapValue";const pi={[ys]:F.ge,[Es]:F.pe,[Nu]:F.ye},_a={[Ge]:F.Pe,[mn]:F.Ie,[Tt]:F.Re,[Je]:F.Ae,[ct]:F.Ve,[gr]:F.de,[pa]:F.fe,[Es]:F.me},Du=new Set(Object.values(_a)),de={booleanValue:!0},X={booleanValue:!1};function W(r){if("nullValue"in r)return 0;if("booleanValue"in r)return 2;if("integerValue"in r||"doubleValue"in r)return 3;if("timestampValue"in r)return 4;if("stringValue"in r)return 7;if("bytesValue"in r)return 8;if("referenceValue"in r)return 9;if("geoPointValue"in r)return 11;if("arrayValue"in r)return 13;if(!("mapValue"in r))return v(28295,{value:r});switch(Va(r)){case F.ye:return 6;case F.pe:return 9007199254740991;case F.ge:return 14;case F.Pe:return 12;case F.Ie:return 10;case F.Re:case F.Ae:return 3;case F.Ve:return 5;case F.de:return 8;case F.fe:return 1;case F.me:return 16;default:return 15}}function Ie(r,e,t){if(r===e)return!0;const n=W(r);if(n!==W(e))return!1;switch(n){case 0:case 9007199254740991:case 16:case 1:return!0;case 2:return r.booleanValue===e.booleanValue;case 6:return Mt(r).isEqual(Mt(e));case 4:return(function(i,a){if(typeof i.timestampValue=="string"&&typeof a.timestampValue=="string"&&i.timestampValue.length===a.timestampValue.length)return i.timestampValue===a.timestampValue;const o=Ye(i.timestampValue),u=Ye(a.timestampValue);return o.seconds===u.seconds&&o.nanos===u.nanos})(r,e);case 7:return r.stringValue===e.stringValue;case 8:return(function(i,a){return Ta(i,a)===0})(r,e);case 9:return r.referenceValue===e.referenceValue;case 11:return(function(i,a){return $(i.geoPointValue.latitude)===$(a.geoPointValue.latitude)&&$(i.geoPointValue.longitude)===$(a.geoPointValue.longitude)})(r,e);case 3:return(function(i,a,o){if(Ve(i)&&Ve(a))return ya(i,a)===0;if("integerValue"in i&&"integerValue"in a||Xe(i)&&Xe(a))return _n(i)===_n(a);let u,c;if("doubleValue"in i&&"doubleValue"in a)u=$(i.doubleValue),c=$(a.doubleValue);else{if(!(o!=null&&o.be))return!1;u=$(i.integerValue??i.doubleValue),c=$(a.integerValue??a.doubleValue)}return u===c?!!(o!=null&&o.Se)||fn(u)===fn(c):!!(o===void 0||o.xe)&&isNaN(u)&&isNaN(c)})(r,e,t);case 13:return Dt(r.arrayValue.values||[],e.arrayValue.values||[],(s,i)=>Ie(s,i,t));case 14:case 15:return(function(i,a,o){const u=i.mapValue.fields||{},c=a.mapValue.fields||{};if(_t(u)!==_t(c))return!1;for(const l in u)if(u.hasOwnProperty(l)&&(c[l]===void 0||!Ie(u[l],c[l],o)))return!1;return!0})(r,e,t);case 5:return Ea(r,e)===0;case 12:return wa(r,e)===0;case 10:return Ia(r,e)===0;default:return v(52216,{left:r})}}function pn(r,e){return(r.values||[]).find(t=>Ie(t,e))!==void 0}function me(r,e){if(r===e)return 0;const t=W(r),n=W(e);if(t!==n)return N(t,n);switch(t){case 0:case 1:case 16:case 9007199254740991:return 0;case 2:return N(r.booleanValue,e.booleanValue);case 3:return gn(r,e);case 4:return gi(r.timestampValue,e.timestampValue);case 6:return gi(Mt(r),Mt(e));case 7:return ln(r.stringValue,e.stringValue);case 8:return Ta(r,e);case 9:return(function(i,a){const o=i.split("/"),u=a.split("/");for(let c=0;c<o.length&&c<u.length;c++){const l=N(o[c],u[c]);if(l!==0)return l}return N(o.length,u.length)})(r.referenceValue,e.referenceValue);case 11:return(function(i,a){const o=N($(i.latitude),$(a.latitude));return o!==0?o:N($(i.longitude),$(a.longitude))})(r.geoPointValue,e.geoPointValue);case 13:return yi(r.arrayValue,e.arrayValue);case 14:return(function(i,a){var d,_,y,x;const o=i.fields||{},u=a.fields||{},c=(d=o[dn])==null?void 0:d.arrayValue,l=(_=u[dn])==null?void 0:_.arrayValue,h=N(((y=c==null?void 0:c.values)==null?void 0:y.length)||0,((x=l==null?void 0:l.values)==null?void 0:x.length)||0);return h!==0?h:yi(c,l)})(r.mapValue,e.mapValue);case 15:return(function(i,a){if(i===zn.mapValue&&a===zn.mapValue)return 0;if(i===zn.mapValue)return 1;if(a===zn.mapValue)return-1;const o=i.fields||{},u=Object.keys(o),c=a.fields||{},l=Object.keys(c);u.sort(),l.sort();for(let h=0;h<u.length&&h<l.length;++h){const d=ln(u[h],l[h]);if(d!==0)return d;const _=me(o[u[h]],c[l[h]]);if(_!==0)return _}return N(u.length,l.length)})(r.mapValue,e.mapValue);case 5:return Ea(r,e);case 12:return wa(r,e);case 10:return Ia(r,e);default:throw v(23264,{ve:t})}}function _n(r){let e;return e=Xe(r)?r.mapValue.fields[Tt].integerValue:r.integerValue||r.doubleValue,$(e)}function ga(r){return r.mapValue.fields[Je].stringValue}function gn(r,e){if(Ve(r)||Ve(e))return ya(r,e);const t=_n(r),n=_n(e);return isNaN(t)?isNaN(n)?0:-1:isNaN(n)?1:N(t,n)}function ya(r,e){const t=_i(r),n=_i(e);return t.ue()&&n.ue()?0:t.isNaN()?n.isNaN()?0:-1:n.isNaN()?1:t.compareTo(n)}function _i(r){return Ve(r)?V.fromString(ga(r)):V.fromNumber(_n(r))}function gi(r,e){if(typeof r=="string"&&typeof e=="string"&&r.length===e.length)return N(r,e);const t=Ye(r),n=Ye(e),s=N(t.seconds,n.seconds);return s!==0?s:N(t.nanos,n.nanos)}function yi(r,e){const t=r.values||[],n=e.values||[];for(let s=0;s<t.length&&s<n.length;++s){const i=me(t[s],n[s]);if(i!==void 0&&i!==0)return i}return N(t.length,n.length)}function Ea(r,e){var o,u,c,l,h,d,_,y,x,P,k,O;const t=(c=(u=(o=r.mapValue.fields)==null?void 0:o[ct].mapValue)==null?void 0:u.fields)==null?void 0:c[nr],n=(d=(h=(l=e.mapValue.fields)==null?void 0:l[ct].mapValue)==null?void 0:h.fields)==null?void 0:d[nr],s=(x=(y=(_=r.mapValue.fields)==null?void 0:_[ct].mapValue)==null?void 0:y.fields)==null?void 0:x[rr],i=(O=(k=(P=e.mapValue.fields)==null?void 0:P[ct].mapValue)==null?void 0:k.fields)==null?void 0:O[rr],a=gn(t,n);return a!==0?a:gn(s,i)}function Ei(r){var o;if("bytesValue"in r)return{subtype:0,bytes:yt(r.bytesValue)};const e=(o=r.mapValue)==null?void 0:o.fields,t=e==null?void 0:e[gr],n=t==null?void 0:t.bytesValue;if(!n)throw new Error("Received incorrect value for BsonBinaryData");const s=yt(n).toUint8Array();if(s.length===0)throw new Error("Received empty bytesValue for BsonBinaryData");const i=s[0],a=s.slice(1);return{subtype:i,bytes:q.fromUint8Array(a)}}function Ta(r,e){const t=Ei(r),n=Ei(e);return t.subtype!==n.subtype?t.subtype<n.subtype?-1:1:t.bytes.compareTo(n.bytes)}function wa(r,e){var c,l,h,d,_,y,x,P,k,O,re,Ke,Ae,Vt,vt,Qt;const t=r.mapValue.fields,n=((d=(h=(l=(c=t==null?void 0:t[Ge])==null?void 0:c.mapValue)==null?void 0:l.fields)==null?void 0:h[er])==null?void 0:d.stringValue)??"",s=((P=(x=(y=(_=t==null?void 0:t[Ge])==null?void 0:_.mapValue)==null?void 0:y.fields)==null?void 0:x[tr])==null?void 0:P.stringValue)??"",i=e.mapValue.fields,a=((Ke=(re=(O=(k=i==null?void 0:i[Ge])==null?void 0:k.mapValue)==null?void 0:O.fields)==null?void 0:re[er])==null?void 0:Ke.stringValue)??"",o=((Qt=(vt=(Vt=(Ae=i==null?void 0:i[Ge])==null?void 0:Ae.mapValue)==null?void 0:Vt.fields)==null?void 0:vt[tr])==null?void 0:Qt.stringValue)??"",u=ln(n,a);return u!==0?u:N(s,o)}function Ia(r,e){var t,n,s,i;return ln(((n=(t=r.mapValue.fields)==null?void 0:t[mn])==null?void 0:n.stringValue)??"",((i=(s=e.mapValue.fields)==null?void 0:s[mn])==null?void 0:i.stringValue)??"")}function Ot(r){return Qr(r)}function Qr(r){return"nullValue"in r?"null":"booleanValue"in r?""+r.booleanValue:"integerValue"in r?""+r.integerValue:"doubleValue"in r?""+r.doubleValue:"timestampValue"in r?(function(t){const n=Ye(t);return`time(${n.seconds},${n.nanos})`})(r.timestampValue):"stringValue"in r?r.stringValue:"bytesValue"in r?(function(t){return yt(t).toBase64()})(r.bytesValue):"referenceValue"in r?(function(t){return A.fromName(t).toString()})(r.referenceValue):"geoPointValue"in r?(function(t){return`geo(${t.latitude},${t.longitude})`})(r.geoPointValue):"arrayValue"in r?(function(t){let n="[",s=!0;for(const i of t.values||[])s?s=!1:n+=",",n+=Qr(i);return n+"]"})(r.arrayValue):"mapValue"in r?(function(t){const n=Object.keys(t.fields||{}).sort();let s="{",i=!0;for(const a of n)i?i=!1:s+=",",s+=`${a}:${Qr(t.fields[a])}`;return s+"}"})(r.mapValue):v(61005,{value:r})}function sr(r){switch(W(r)){case 0:case 2:return 4;case 3:return Ve(r)?16:8;case 4:case 11:return 16;case 6:const e=Dn(r);return e?16+sr(e):16;case 7:return 2*r.stringValue.length;case 8:return"bytesValue"in r?yt(r.bytesValue).approximateByteSize():Ti(r.mapValue);case 9:return r.referenceValue.length;case 13:return(function(n){return(n.values||[]).reduce((s,i)=>s+sr(i),0)})(r.arrayValue);case 14:case 15:case 12:case 10:case 5:case 1:case 16:return Ti(r.mapValue);default:throw v(13486,{value:r})}}function Ti(r){let e=0;return it(r.fields,(t,n)=>{e+=t.length+sr(n)}),e}function Pe(r){return!!r&&"integerValue"in r}function be(r){return!!r&&"doubleValue"in r}function Ve(r){var t;if(!((t=r.mapValue)!=null&&t.fields))return!1;const e=r.mapValue.fields;return _t(e)===1&&e[Je]&&!!e[Je].stringValue}function Xe(r){var t,n;if(!((t=r.mapValue)!=null&&t.fields))return!1;const e=r.mapValue.fields;return _t(e)===1&&((n=e[Tt])==null?void 0:n.integerValue)!==void 0}function $e(r){return Pe(r)||be(r)||!!r&&Xe(r)||!!r&&Ve(r)}function Ut(r){return!!r&&"arrayValue"in r}function ye(r){return!!r&&"nullValue"in r}function Z(r){return!(!be(r)||!isNaN(Number(r.doubleValue)))||!(!Ve(r)||ga(r)!=="NaN")}function ht(r){return!!r&&"mapValue"in r}function Va(r){var n,s;if(!((n=r.mapValue)!=null&&n.fields))return F.we;const e=r.mapValue.fields,t=(s=e[gs])==null?void 0:s.stringValue;if(t&&pi[t])return pi[t];if(_t(e)===1){const i=Object.keys(e);return _a[i[0]]??F.we}return F.we}function Hr(r){var t,n;return((n=(((t=r==null?void 0:r.mapValue)==null?void 0:t.fields)||{})[gs])==null?void 0:n.stringValue)===ys}function Yr(r){var e,t;return(t=(((e=r==null?void 0:r.mapValue)==null?void 0:e.fields)||{})[dn])==null?void 0:t.arrayValue}function tn(r){if(r.geoPointValue)return{geoPointValue:{...r.geoPointValue}};if(r.timestampValue&&typeof r.timestampValue=="object")return{timestampValue:{...r.timestampValue}};if(r.mapValue){const e={mapValue:{fields:{}}};return it(r.mapValue.fields,(t,n)=>e.mapValue.fields[t]=tn(n)),e}if(r.arrayValue){const e={arrayValue:{values:[]}};for(let t=0;t<(r.arrayValue.values||[]).length;++t)e.arrayValue.values[t]=tn(r.arrayValue.values[t]);return e}return{...r}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ue{constructor(e){this.value=e}static empty(){return new ue({mapValue:{}})}field(e){if(e.isEmpty())return this.value;{let t=this.value;for(let n=0;n<e.length-1;++n)if(t=(t.mapValue.fields||{})[e.get(n)],!ht(t))return null;return t=(t.mapValue.fields||{})[e.lastSegment()],t||null}}set(e,t){this.getFieldsMap(e.popLast())[e.lastSegment()]=tn(t)}setAll(e){let t=Ee.emptyPath(),n={},s=[];e.forEach((a,o)=>{if(!t.isImmediateParentOf(o)){const u=this.getFieldsMap(t);this.applyChanges(u,n,s),n={},s=[],t=o.popLast()}a?n[o.lastSegment()]=tn(a):s.push(o.lastSegment())});const i=this.getFieldsMap(t);this.applyChanges(i,n,s)}delete(e){const t=this.field(e.popLast());ht(t)&&t.mapValue.fields&&delete t.mapValue.fields[e.lastSegment()]}isEqual(e){return Ie(this.value,e.value)}getFieldsMap(e){let t=this.value;t.mapValue.fields||(t.mapValue={fields:{}});for(let n=0;n<e.length;++n){let s=t.mapValue.fields[e.get(n)];ht(s)&&s.mapValue.fields||(s={mapValue:{fields:{}}},t.mapValue.fields[e.get(n)]=s),t=s}return t.mapValue.fields}applyChanges(e,t,n){it(t,(s,i)=>e[s]=i);for(const s of n)delete e[s]}clone(){return new ue(tn(this.value))}}function va(r){const e=[];return it(r.fields,(t,n)=>{const s=new Ee([t]);if(ht(n)&&!(function(a){return Du.has(Va(a))})(n)){const i=va(n.mapValue).fields;if(i.length===0)e.push(s);else for(const a of i)e.push(s.child(a))}else e.push(s)}),new ge(e)}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function Ts(r,e){if(r.useProto3Json){if(isNaN(e))return{doubleValue:"NaN"};if(e===1/0)return{doubleValue:"Infinity"};if(e===-1/0)return{doubleValue:"-Infinity"}}return{doubleValue:fn(e)?"-0":e}}function Ct(r){return{integerValue:""+r}}function yr(r,e,t){return Cu(e)?Ct(e):Ts(r,e)}/**
 * @license
 * Copyright 2018 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Er{constructor(){this._=void 0}}function ku(r,e,t){return r instanceof yn?(function(s,i){const a={fields:{[ha]:{stringValue:la},[da]:{timestampValue:{seconds:s.seconds,nanos:s.nanoseconds}}}};return i&&ps(i)&&(i=Dn(i)),i&&(a.fields[fa]=i),{mapValue:a}})(t,e):r instanceof En?Ra(r,e):r instanceof Tn?Pa(r,e):r instanceof wn?(function(s,i){const a=Aa(s,i),o=wi(a)+wi(s.De);return Ve(a)||Ve(s.De)?{mapValue:{fields:{[Je]:{stringValue:o.toString()}}}}:Xe(a)?be(s.De)?{doubleValue:o}:Pe(s.De)?{integerValue:o.toString()}:{mapValue:{fields:{[Tt]:Ct(o)}}}:Pe(a)&&(Pe(s.De)||Xe(s.De))?Ct(o):Ts(s.serializer,o)})(r,e):r instanceof ir?(function(s,i){return!$e(i)||Z(s.De)?s.De:Z(i)?i:gn(s.De,i)<0?s.De:i})(r,e):r instanceof ar?(function(s,i){return!$e(i)||Z(s.De)?s.De:Z(i)?i:gn(s.De,i)>0?s.De:i})(r,e):void 0}function Mu(r,e,t){return r instanceof En?Ra(r,e):r instanceof Tn?Pa(r,e):t}function Aa(r,e){return r instanceof wn?$e(e)?e:{integerValue:0}:null}class yn extends Er{}class En extends Er{constructor(e){super(),this.elements=e}}function Ra(r,e){const t=ba(e);for(const n of r.elements)t.some(s=>Ie(s,n))||t.push(n);return{arrayValue:{values:t}}}class Tn extends Er{constructor(e){super(),this.elements=e}}function Pa(r,e){let t=ba(e);for(const n of r.elements)t=t.filter(s=>!Ie(s,n));return{arrayValue:{values:t}}}class ws extends Er{constructor(e,t){super(),this.serializer=e,this.De=t}}class wn extends ws{}class ir extends ws{}class ar extends ws{}function wi(r){return Pe(r)?$(r.integerValue):be(r)?$(r.doubleValue):Xe(r)?$(r.mapValue.fields[Tt].integerValue):Ve(r)?parseFloat(r.mapValue.fields[Je].stringValue):0}function ba(r){return Ut(r)&&r.arrayValue.values?r.arrayValue.values.slice():[]}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Lu{constructor(e,t){this.field=e,this.transform=t}}function Ou(r,e){return r.field.isEqual(e.field)&&(function(n,s){return n instanceof En&&s instanceof En||n instanceof Tn&&s instanceof Tn?Dt(n.elements,s.elements,Ie):n instanceof wn&&s instanceof wn||n instanceof ir&&s instanceof ir||n instanceof ar&&s instanceof ar?Ie(n.De,s.De):n instanceof yn&&s instanceof yn})(r.transform,e.transform)}class Uu{constructor(e,t){this.version=e,this.transformResults=t}}class xe{constructor(e,t){this.updateTime=e,this.exists=t}static none(){return new xe}static exists(e){return new xe(void 0,e)}static updateTime(e){return new xe(e)}get isNone(){return this.updateTime===void 0&&this.exists===void 0}isEqual(e){return this.exists===e.exists&&(this.updateTime?!!e.updateTime&&this.updateTime.isEqual(e.updateTime):!e.updateTime)}}function Hn(r,e){return r.updateTime!==void 0?e.isFoundDocument()&&e.version.isEqual(r.updateTime):r.exists===void 0||r.exists===e.isFoundDocument()}class Tr{}function xa(r,e){if(!r.hasLocalMutations||e&&e.fields.length===0)return null;if(e===null)return r.isNoDocument()?new Ca(r.key,xe.none()):new kn(r.key,r.data,xe.none());{const t=r.data,n=ue.empty();let s=new G(Ee.comparator);for(let i of e.fields)if(!s.has(i)){let a=t.field(i);a===null&&i.length>1&&(i=i.popLast(),a=t.field(i)),a===null?n.delete(i):n.set(i,a),s=s.add(i)}return new at(r.key,n,new ge(s.toArray()),xe.none())}}function Fu(r,e,t){r instanceof kn?(function(s,i,a){const o=s.value.clone(),u=Vi(s.fieldTransforms,i,a.transformResults);o.setAll(u),i.convertToFoundDocument(a.version,o).setHasCommittedMutations()})(r,e,t):r instanceof at?(function(s,i,a){if(!Hn(s.precondition,i))return void i.convertToUnknownDocument(a.version);const o=Vi(s.fieldTransforms,i,a.transformResults),u=i.data;u.setAll(Sa(s)),u.setAll(o),i.convertToFoundDocument(a.version,u).setHasCommittedMutations()})(r,e,t):(function(s,i,a){i.convertToNoDocument(a.version).setHasCommittedMutations()})(0,e,t)}function nn(r,e,t,n){return r instanceof kn?(function(i,a,o,u){if(!Hn(i.precondition,a))return o;const c=i.value.clone(),l=vi(i.fieldTransforms,u,a);return c.setAll(l),a.convertToFoundDocument(a.version,c).setHasLocalMutations(),null})(r,e,t,n):r instanceof at?(function(i,a,o,u){if(!Hn(i.precondition,a))return o;const c=vi(i.fieldTransforms,u,a),l=a.data;return l.setAll(Sa(i)),l.setAll(c),a.convertToFoundDocument(a.version,l).setHasLocalMutations(),o===null?null:o.unionWith(i.fieldMask.fields).unionWith(i.fieldTransforms.map(h=>h.field))})(r,e,t,n):(function(i,a,o){return Hn(i.precondition,a)?(a.convertToNoDocument(a.version).setHasLocalMutations(),null):o})(r,e,t)}function Bu(r,e){let t=null;for(const n of r.fieldTransforms){const s=e.data.field(n.field),i=Aa(n.transform,s||null);i!=null&&(t===null&&(t=ue.empty()),t.set(n.field,i))}return t||null}function Ii(r,e){return r.type===e.type&&!!r.key.isEqual(e.key)&&!!r.precondition.isEqual(e.precondition)&&!!(function(n,s){return n===void 0&&s===void 0||!(!n||!s)&&Dt(n,s,(i,a)=>Ou(i,a))})(r.fieldTransforms,e.fieldTransforms)&&(r.type===0?r.value.isEqual(e.value):r.type!==1||r.data.isEqual(e.data)&&r.fieldMask.isEqual(e.fieldMask))}class kn extends Tr{constructor(e,t,n,s=[]){super(),this.key=e,this.value=t,this.precondition=n,this.fieldTransforms=s,this.type=0}getFieldMask(){return null}}class at extends Tr{constructor(e,t,n,s,i=[]){super(),this.key=e,this.data=t,this.fieldMask=n,this.precondition=s,this.fieldTransforms=i,this.type=1}getFieldMask(){return this.fieldMask}}function Sa(r){const e=new Map;return r.fieldMask.fields.forEach(t=>{if(!t.isEmpty()){const n=r.data.field(t);e.set(t,n)}}),e}function Vi(r,e,t){const n=new Map;I(r.length===t.length,32656,{Ce:t.length,Fe:r.length});for(let s=0;s<t.length;s++){const i=r[s],a=i.transform,o=e.data.field(i.field);n.set(i.field,Mu(a,o,t[s]))}return n}function vi(r,e,t){const n=new Map;for(const s of r){const i=s.transform,a=t.data.field(s.field);n.set(s.field,ku(i,a,e))}return n}class Ca extends Tr{constructor(e,t){super(),this.key=e,this.precondition=t,this.type=2,this.fieldTransforms=[]}getFieldMask(){return null}}class qu extends Tr{constructor(e,t){super(),this.key=e,this.precondition=t,this.type=3,this.fieldTransforms=[]}getFieldMask(){return null}}/**
 * @license
 * Copyright 2022 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class or{constructor(e,t){this.position=e,this.inclusive=t}}function Ai(r,e,t){let n=0;for(let s=0;s<r.position.length;s++){const i=e[s],a=r.position[s];if(i.field.isKeyField()?n=A.comparator(A.fromName(a.referenceValue),t.key):n=me(a,t.data.field(i.field)),i.dir==="desc"&&(n*=-1),n!==0)break}return n}function Ri(r,e){if(r===null)return e===null;if(e===null||r.inclusive!==e.inclusive||r.position.length!==e.position.length)return!1;for(let t=0;t<r.position.length;t++)if(!Ie(r.position[t],e.position[t]))return!1;return!0}/**
 * @license
 * Copyright 2022 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Na{}class Q extends Na{constructor(e,t,n){super(),this.field=e,this.op=t,this.value=n}static create(e,t,n){return e.isKeyField()?t==="in"||t==="not-in"?this.createKeyFieldInFilter(e,t,n):new zu(e,t,n):t==="array-contains"?new Gu(e,n):t==="in"?new Wu(e,n):t==="not-in"?new Qu(e,n):t==="array-contains-any"?new Hu(e,n):new Q(e,t,n)}static createKeyFieldInFilter(e,t,n){return t==="in"?new Ku(e,n):new ju(e,n)}matches(e){const t=e.data.field(this.field);return this.op==="!="?t!==null&&t.nullValue===void 0&&this.matchesComparison(me(t,this.value)):t!==null&&W(this.value)===W(t)&&this.matchesComparison(me(t,this.value))}matchesComparison(e){switch(this.op){case"<":return e<0;case"<=":return e<=0;case"==":return e===0;case"!=":return e!==0;case">":return e>0;case">=":return e>=0;default:return v(47266,{operator:this.op})}}isInequality(){return["<","<=",">",">=","!=","not-in"].indexOf(this.op)>=0}getFlattenedFilters(){return[this]}getFilters(){return[this]}}class De extends Na{constructor(e,t){super(),this.filters=e,this.op=t,this.Oe=null}static create(e,t){return new De(e,t)}matches(e){return Da(this)?this.filters.find(t=>!t.matches(e))===void 0:this.filters.find(t=>t.matches(e))!==void 0}getFlattenedFilters(){return this.Oe!==null||(this.Oe=this.filters.reduce((e,t)=>e.concat(t.getFlattenedFilters()),[])),this.Oe}getFilters(){return Object.assign([],this.filters)}}function Da(r){return r.op==="and"}function ka(r){return $u(r)&&Da(r)}function $u(r){for(const e of r.filters)if(e instanceof De)return!1;return!0}function Jr(r){if(r instanceof Q)return r.field.canonicalString()+r.op.toString()+Ot(r.value);if(ka(r))return r.filters.map(e=>Jr(e)).join(",");{const e=r.filters.map(t=>Jr(t)).join(",");return`${r.op}(${e})`}}function Ma(r,e){return r instanceof Q?(function(n,s){return s instanceof Q&&n.op===s.op&&n.field.isEqual(s.field)&&Ie(n.value,s.value)})(r,e):r instanceof De?(function(n,s){return s instanceof De&&n.op===s.op&&n.filters.length===s.filters.length?n.filters.reduce((i,a,o)=>i&&Ma(a,s.filters[o]),!0):!1})(r,e):void v(19439)}function La(r){return r instanceof Q?(function(t){return`${t.field.canonicalString()} ${t.op} ${Ot(t.value)}`})(r):r instanceof De?(function(t){return t.op.toString()+" {"+t.getFilters().map(La).join(" ,")+"}"})(r):"Filter"}class zu extends Q{constructor(e,t,n){super(e,t,n),this.key=A.fromName(n.referenceValue)}matches(e){const t=A.comparator(e.key,this.key);return this.matchesComparison(t)}}class Ku extends Q{constructor(e,t){super(e,"in",t),this.keys=Oa("in",t)}matches(e){return this.keys.some(t=>t.isEqual(e.key))}}class ju extends Q{constructor(e,t){super(e,"not-in",t),this.keys=Oa("not-in",t)}matches(e){return!this.keys.some(t=>t.isEqual(e.key))}}function Oa(r,e){var t;return(((t=e.arrayValue)==null?void 0:t.values)||[]).map(n=>A.fromName(n.referenceValue))}class Gu extends Q{constructor(e,t){super(e,"array-contains",t)}matches(e){const t=e.data.field(this.field);return Ut(t)&&pn(t.arrayValue,this.value)}}class Wu extends Q{constructor(e,t){super(e,"in",t)}matches(e){const t=e.data.field(this.field);return t!==null&&pn(this.value.arrayValue,t)}}class Qu extends Q{constructor(e,t){super(e,"not-in",t)}matches(e){if(pn(this.value.arrayValue,{nullValue:"NULL_VALUE"}))return!1;const t=e.data.field(this.field);return t!==null&&t.nullValue===void 0&&!pn(this.value.arrayValue,t)}}class Hu extends Q{constructor(e,t){super(e,"array-contains-any",t)}matches(e){const t=e.data.field(this.field);return!(!Ut(t)||!t.arrayValue.values)&&t.arrayValue.values.some(n=>pn(this.value.arrayValue,n))}}/**
 * @license
 * Copyright 2022 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ur{constructor(e,t="asc"){this.field=e,this.dir=t}}function Yu(r,e){return r.dir===e.dir&&r.field.isEqual(e.field)}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class S{static fromTimestamp(e){return new S(e)}static min(){return new S(new L(0,0))}static max(){return new S(new L(253402300799,999999999))}constructor(e){this.timestamp=e}compareTo(e){return this.timestamp._compareTo(e.timestamp)}isEqual(e){return this.timestamp.isEqual(e.timestamp)}toMicroseconds(){return 1e6*this.timestamp.seconds+this.timestamp.nanoseconds/1e3}toString(){return"SnapshotVersion("+this.timestamp.toString()+")"}toTimestamp(){return this.timestamp}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ae{constructor(e,t,n,s,i,a,o){this.key=e,this.documentType=t,this.version=n,this.readTime=s,this.createTime=i,this.data=a,this.documentState=o}static newInvalidDocument(e){return new ae(e,0,S.min(),S.min(),S.min(),ue.empty(),0)}static newFoundDocument(e,t,n,s){return new ae(e,1,t,S.min(),n,s,0)}static newNoDocument(e,t){return new ae(e,2,t,S.min(),S.min(),ue.empty(),0)}static newUnknownDocument(e,t){return new ae(e,3,t,S.min(),S.min(),ue.empty(),2)}convertToFoundDocument(e,t){return!this.createTime.isEqual(S.min())||this.documentType!==2&&this.documentType!==0||(this.createTime=e),this.version=e,this.documentType=1,this.data=t,this.documentState=0,this}convertToNoDocument(e){return this.version=e,this.documentType=2,this.data=ue.empty(),this.documentState=0,this}convertToUnknownDocument(e){return this.version=e,this.documentType=3,this.data=ue.empty(),this.documentState=2,this}setHasCommittedMutations(){return this.documentState=2,this}setHasLocalMutations(){return this.documentState=1,this.version=S.min(),this}setReadTime(e){return this.readTime=e,this}get hasLocalMutations(){return this.documentState===1}get hasCommittedMutations(){return this.documentState===2}get hasPendingWrites(){return this.hasLocalMutations||this.hasCommittedMutations}isValidDocument(){return this.documentType!==0}isFoundDocument(){return this.documentType===1}isNoDocument(){return this.documentType===2}isUnknownDocument(){return this.documentType===3}isEqual(e){return e instanceof ae&&this.key.isEqual(e.key)&&this.version.isEqual(e.version)&&this.documentType===e.documentType&&this.documentState===e.documentState&&this.data.isEqual(e.data)}mutableCopy(){return new ae(this.key,this.documentType,this.version,this.readTime,this.createTime,this.data.clone(),this.documentState)}toString(){return`Document(${this.key}, ${this.version}, ${JSON.stringify(this.data.value)}, {createTime: ${this.createTime}}), {documentType: ${this.documentType}}), {documentState: ${this.documentState}})`}}/**
 * @license
 * Copyright 2021 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const In=-1;function Ju(r,e){const t=r.toTimestamp().seconds,n=r.toTimestamp().nanoseconds+1,s=S.fromTimestamp(n===1e9?new L(t+1,0):new L(t,n));return new Ze(s,A.empty(),e)}function Xu(r){return new Ze(r.readTime,r.key,In)}class Ze{constructor(e,t,n){this.readTime=e,this.documentKey=t,this.largestBatchId=n}static min(){return new Ze(S.min(),A.empty(),In)}static max(){return new Ze(S.max(),A.empty(),In)}}function Zu(r,e){let t=r.readTime.compareTo(e.readTime);return t!==0?t:(t=A.comparator(r.documentKey,e.documentKey),t!==0?t:N(r.largestBatchId,e.largestBatchId))}/**
 * @license
 * Copyright 2019 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ec{constructor(e,t=null,n=[],s=[],i=null,a=null,o=null){this.path=e,this.collectionGroup=t,this.orderBy=n,this.filters=s,this.limit=i,this.startAt=a,this.endAt=o,this.Me=null}}function Pi(r,e=null,t=[],n=[],s=null,i=null,a=null){return new ec(r,e,t,n,s,i,a)}function Ua(r){const e=C(r);if(e.Me===null){let t=e.path.canonicalString();e.collectionGroup!==null&&(t+="|cg:"+e.collectionGroup),t+="|f:",t+=e.filters.map(n=>Jr(n)).join(","),t+="|ob:",t+=e.orderBy.map(n=>(function(i){return i.field.canonicalString()+i.dir})(n)).join(","),_r(e.limit)||(t+="|l:",t+=e.limit),e.startAt&&(t+="|lb:",t+=e.startAt.inclusive?"b:":"a:",t+=e.startAt.position.map(n=>Ot(n)).join(",")),e.endAt&&(t+="|ub:",t+=e.endAt.inclusive?"a:":"b:",t+=e.endAt.position.map(n=>Ot(n)).join(",")),e.Me=t}return e.Me}function Fa(r,e){if(r.limit!==e.limit||r.orderBy.length!==e.orderBy.length)return!1;for(let t=0;t<r.orderBy.length;t++)if(!Yu(r.orderBy[t],e.orderBy[t]))return!1;if(r.filters.length!==e.filters.length)return!1;for(let t=0;t<r.filters.length;t++)if(!Ma(r.filters[t],e.filters[t]))return!1;return r.collectionGroup===e.collectionGroup&&!!r.path.isEqual(e.path)&&!!Ri(r.startAt,e.startAt)&&Ri(r.endAt,e.endAt)}function ut(r){return!!r.isCorePipeline}function Ba(r){return!!r.path&&A.isDocumentKey(r.path)&&r.collectionGroup===null&&r.filters.length===0}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class wr{constructor(e,t=null,n=[],s=[],i=null,a="F",o=null,u=null){this.path=e,this.collectionGroup=t,this.explicitOrderBy=n,this.filters=s,this.limit=i,this.limitType=a,this.startAt=o,this.endAt=u,this.Ne=null,this.Be=null,this.Le=null,this.startAt,this.endAt}}function tc(r,e,t,n,s,i,a,o){return new wr(r,e,t,n,s,i,a,o)}function Is(r){return new wr(r)}function bi(r){return r.filters.length===0&&r.limit===null&&r.startAt==null&&r.endAt==null&&(r.explicitOrderBy.length===0||r.explicitOrderBy.length===1&&r.explicitOrderBy[0].field.isKeyField())}function nc(r){return A.isDocumentKey(r.path)&&r.collectionGroup===null&&r.filters.length===0}function rc(r){return r.collectionGroup!==null}function rn(r){const e=C(r);if(e.Ne===null){e.Ne=[];const t=new Set;for(const i of e.explicitOrderBy)e.Ne.push(i),t.add(i.field.canonicalString());const n=e.explicitOrderBy.length>0?e.explicitOrderBy[e.explicitOrderBy.length-1].dir:"asc";(function(a){let o=new G(Ee.comparator);return a.filters.forEach(u=>{u.getFlattenedFilters().forEach(c=>{c.isInequality()&&(o=o.add(c.field))})}),o})(e).forEach(i=>{t.has(i.canonicalString())||i.isKeyField()||e.Ne.push(new ur(i,n))}),t.has(Ee.keyField().canonicalString())||e.Ne.push(new ur(Ee.keyField(),n))}return e.Ne}function Se(r){const e=C(r);return e.Be||(e.Be=sc(e,rn(r))),e.Be}function sc(r,e){if(r.limitType==="F")return Pi(r.path,r.collectionGroup,e,r.filters,r.limit,r.startAt,r.endAt);{e=e.map(s=>{const i=s.dir==="desc"?"asc":"desc";return new ur(s.field,i)});const t=r.endAt?new or(r.endAt.position,r.endAt.inclusive):null,n=r.startAt?new or(r.startAt.position,r.startAt.inclusive):null;return Pi(r.path,r.collectionGroup,e,r.filters,r.limit,t,n)}}function Xr(r,e,t){return new wr(r.path,r.collectionGroup,r.explicitOrderBy.slice(),r.filters.slice(),e,t,r.startAt,r.endAt)}function ic(r,e){return Fa(Se(r),Se(e))&&r.limitType===e.limitType}function sn(r){return`Query(target=${(function(t){let n=t.path.canonicalString();return t.collectionGroup!==null&&(n+=" collectionGroup="+t.collectionGroup),t.filters.length>0&&(n+=`, filters: [${t.filters.map(s=>La(s)).join(", ")}]`),_r(t.limit)||(n+=", limit: "+t.limit),t.orderBy.length>0&&(n+=`, orderBy: [${t.orderBy.map(s=>(function(a){return`${a.field.canonicalString()} (${a.dir})`})(s)).join(", ")}]`),t.startAt&&(n+=", startAt: ",n+=t.startAt.inclusive?"b:":"a:",n+=t.startAt.position.map(s=>Ot(s)).join(",")),t.endAt&&(n+=", endAt: ",n+=t.endAt.inclusive?"a:":"b:",n+=t.endAt.position.map(s=>Ot(s)).join(",")),`Target(${n})`})(Se(r))}; limitType=${r.limitType})`}function Ir(r,e){return e.isFoundDocument()&&(function(n,s){const i=s.key.path;return n.collectionGroup!==null?s.key.hasCollectionId(n.collectionGroup)&&n.path.isPrefixOf(i):A.isDocumentKey(n.path)?n.path.isEqual(i):n.path.isImmediateParentOf(i)})(r,e)&&(function(n,s){for(const i of rn(n))if(!i.field.isKeyField()&&s.data.field(i.field)===null)return!1;return!0})(r,e)&&(function(n,s){for(const i of n.filters)if(!i.matches(s))return!1;return!0})(r,e)&&(function(n,s){return!(n.startAt&&!(function(a,o,u){const c=Ai(a,o,u);return a.inclusive?c<=0:c<0})(n.startAt,rn(n),s)||n.endAt&&!(function(a,o,u){const c=Ai(a,o,u);return a.inclusive?c>=0:c>0})(n.endAt,rn(n),s))})(r,e)}function Vs(r){return(e,t)=>{let n=!1;for(const s of rn(r)){const i=ac(s,e,t);if(i!==0)return i;n=n||s.field.isKeyField()}return 0}}function ac(r,e,t){const n=r.field.isKeyField()?A.comparator(e.key,t.key):(function(i,a,o){const u=a.data.field(i),c=o.data.field(i);return u!==null&&c!==null?me(u,c):v(42886)})(r.field,e,t);switch(r.dir){case"asc":return n;case"desc":return-1*n;default:return v(19790,{direction:r.dir})}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class oc{constructor(e,t){this.count=e,this.unchangedNames=t}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */var K,M;function uc(r){switch(r){case g.OK:return v(64938);case g.CANCELLED:case g.UNKNOWN:case g.DEADLINE_EXCEEDED:case g.RESOURCE_EXHAUSTED:case g.INTERNAL:case g.UNAVAILABLE:case g.UNAUTHENTICATED:return!1;case g.INVALID_ARGUMENT:case g.NOT_FOUND:case g.ALREADY_EXISTS:case g.PERMISSION_DENIED:case g.FAILED_PRECONDITION:case g.ABORTED:case g.OUT_OF_RANGE:case g.UNIMPLEMENTED:case g.DATA_LOSS:return!0;default:return v(15467,{code:r})}}function qa(r){if(r===void 0)return qe("GRPC error has no .code"),g.UNKNOWN;switch(r){case K.OK:return g.OK;case K.CANCELLED:return g.CANCELLED;case K.UNKNOWN:return g.UNKNOWN;case K.DEADLINE_EXCEEDED:return g.DEADLINE_EXCEEDED;case K.RESOURCE_EXHAUSTED:return g.RESOURCE_EXHAUSTED;case K.INTERNAL:return g.INTERNAL;case K.UNAVAILABLE:return g.UNAVAILABLE;case K.UNAUTHENTICATED:return g.UNAUTHENTICATED;case K.INVALID_ARGUMENT:return g.INVALID_ARGUMENT;case K.NOT_FOUND:return g.NOT_FOUND;case K.ALREADY_EXISTS:return g.ALREADY_EXISTS;case K.PERMISSION_DENIED:return g.PERMISSION_DENIED;case K.FAILED_PRECONDITION:return g.FAILED_PRECONDITION;case K.ABORTED:return g.ABORTED;case K.OUT_OF_RANGE:return g.OUT_OF_RANGE;case K.UNIMPLEMENTED:return g.UNIMPLEMENTED;case K.DATA_LOSS:return g.DATA_LOSS;default:return v(39323,{code:r})}}(M=K||(K={}))[M.OK=0]="OK",M[M.CANCELLED=1]="CANCELLED",M[M.UNKNOWN=2]="UNKNOWN",M[M.INVALID_ARGUMENT=3]="INVALID_ARGUMENT",M[M.DEADLINE_EXCEEDED=4]="DEADLINE_EXCEEDED",M[M.NOT_FOUND=5]="NOT_FOUND",M[M.ALREADY_EXISTS=6]="ALREADY_EXISTS",M[M.PERMISSION_DENIED=7]="PERMISSION_DENIED",M[M.UNAUTHENTICATED=16]="UNAUTHENTICATED",M[M.RESOURCE_EXHAUSTED=8]="RESOURCE_EXHAUSTED",M[M.FAILED_PRECONDITION=9]="FAILED_PRECONDITION",M[M.ABORTED=10]="ABORTED",M[M.OUT_OF_RANGE=11]="OUT_OF_RANGE",M[M.UNIMPLEMENTED=12]="UNIMPLEMENTED",M[M.INTERNAL=13]="INTERNAL",M[M.UNAVAILABLE=14]="UNAVAILABLE",M[M.DATA_LOSS=15]="DATA_LOSS";/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class wt{constructor(e,t){this.mapKeyFn=e,this.equalsFn=t,this.inner={},this.innerSize=0}get(e){const t=this.mapKeyFn(e),n=this.inner[t];if(n!==void 0){for(const[s,i]of n)if(this.equalsFn(s,e))return i}}has(e){return this.get(e)!==void 0}set(e,t){const n=this.mapKeyFn(e),s=this.inner[n];if(s===void 0)return this.inner[n]=[[e,t]],void this.innerSize++;for(let i=0;i<s.length;i++)if(this.equalsFn(s[i][0],e))return void(s[i]=[e,t]);s.push([e,t]),this.innerSize++}delete(e){const t=this.mapKeyFn(e),n=this.inner[t];if(n===void 0)return!1;for(let s=0;s<n.length;s++)if(this.equalsFn(n[s][0],e))return n.length===1?delete this.inner[t]:n.splice(s,1),this.innerSize--,!0;return!1}forEach(e){it(this.inner,(t,n)=>{for(const[s,i]of n)e(s,i)})}isEmpty(){return ua(this.inner)}size(){return this.innerSize}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const cc=new B(A.comparator);function he(){return cc}const $a=new B(A.comparator);function Pt(...r){let e=$a;for(const t of r)e=e.insert(t.key,t);return e}function za(r){let e=$a;return r.forEach((t,n)=>e=e.insert(t,n.overlayedDocument)),e}function je(){return an()}function Ka(){return an()}function an(){return new wt(r=>r.toString(),(r,e)=>r.isEqual(e))}const lc=new B(A.comparator),hc=new G(A.comparator);function D(...r){let e=hc;for(const t of r)e=e.add(t);return e}const fc=new G(N);function dc(){return fc}/**
 * @license
 * Copyright 2023 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function mc(){return new TextEncoder}/**
 * @license
 * Copyright 2022 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const pc=new lt([4294967295,4294967295],0);function xi(r){const e=mc().encode(r),t=new mu;return t.update(e),new Uint8Array(t.digest())}function Si(r){const e=new DataView(r.buffer),t=e.getUint32(0,!0),n=e.getUint32(4,!0),s=e.getUint32(8,!0),i=e.getUint32(12,!0);return[new lt([t,n],0),new lt([s,i],0)]}class vs{constructor(e,t,n){if(this.bitmap=e,this.padding=t,this.hashCount=n,t<0||t>=8)throw new Xt(`Invalid padding: ${t}`);if(n<0)throw new Xt(`Invalid hash count: ${n}`);if(e.length>0&&this.hashCount===0)throw new Xt(`Invalid hash count: ${n}`);if(e.length===0&&t!==0)throw new Xt(`Invalid padding when bitmap length is 0: ${t}`);this.$e=8*e.length-t,this.Ue=lt.fromNumber(this.$e)}ke(e,t,n){let s=e.add(t.multiply(lt.fromNumber(n)));return s.compare(pc)===1&&(s=new lt([s.getBits(0),s.getBits(1)],0)),s.modulo(this.Ue).toNumber()}Qe(e){return!!(this.bitmap[Math.floor(e/8)]&1<<e%8)}mightContain(e){if(this.$e===0)return!1;const t=xi(e),[n,s]=Si(t);for(let i=0;i<this.hashCount;i++){const a=this.ke(n,s,i);if(!this.Qe(a))return!1}return!0}static create(e,t,n){const s=e%8==0?0:8-e%8,i=new Uint8Array(Math.ceil(e/8)),a=new vs(i,s,t);return n.forEach(o=>a.insert(o)),a}insert(e){if(this.$e===0)return;const t=xi(e),[n,s]=Si(t);for(let i=0;i<this.hashCount;i++){const a=this.ke(n,s,i);this.qe(a)}}qe(e){const t=Math.floor(e/8),n=e%8;this.bitmap[t]|=1<<n}}class Xt extends Error{constructor(){super(...arguments),this.name="BloomFilterError"}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Mn{constructor(e,t,n,s,i,a){this.snapshotVersion=e,this.targetChanges=t,this.targetMismatches=n,this.documentUpdates=s,this.augmentedDocumentUpdates=i,this.resolvedLimboDocuments=a}static createSynthesizedRemoteEventForCurrentChange(e,t,n){const s=new Map;return s.set(e,Ln.createSynthesizedTargetChangeForCurrentChange(e,t,n)),new Mn(S.min(),s,new B(N),he(),he(),D())}}class Ln{constructor(e,t,n,s,i){this.resumeToken=e,this.current=t,this.addedDocuments=n,this.modifiedDocuments=s,this.removedDocuments=i}static createSynthesizedTargetChangeForCurrentChange(e,t,n){return new Ln(n,t,D(),D(),D())}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Yn{constructor(e,t,n,s){this.Ke=e,this.removedTargetIds=t,this.key=n,this.We=s}}class ja{constructor(e,t){this.targetId=e,this.Ge=t}}class Ga{constructor(e,t,n=q.EMPTY_BYTE_STRING,s=null){this.state=e,this.targetIds=t,this.resumeToken=n,this.cause=s}}class Ci{constructor(e){this.targetId=e,this.je=0,this.ze=Ni(),this.He=q.EMPTY_BYTE_STRING,this.Je=!1,this.Ye=!0}get current(){return this.Je}get resumeToken(){return this.He}get Ze(){return this.je!==0}get Xe(){return this.Ye}et(e){e.approximateByteSize()>0&&(this.Ye=!0,this.He=e)}tt(){let e=D(),t=D(),n=D();return this.ze.forEach((s,i)=>{switch(i){case 0:e=e.add(s);break;case 2:t=t.add(s);break;case 1:n=n.add(s);break;default:v(38017,{changeType:i})}}),new Ln(this.He,this.Je,e,t,n)}nt(){this.Ye=!1,this.ze=Ni()}rt(e,t){this.Ye=!0,this.ze=this.ze.insert(e,t)}it(e){this.Ye=!0,this.ze=this.ze.remove(e)}st(){this.je+=1}_t(){this.je-=1,I(this.je>=0,3241,{je:this.je,targetId:this.targetId})}ot(){this.Ye=!0,this.Je=!0}}const Ht="WatchChangeAggregator";class _c{constructor(e){this.ut=e,this.ct=new Map,this.lt=he(),this.Et=Kn(),this.ht=he(),this.Tt=Kn(),this.Pt=new B(N)}It(e){for(const t of e.Ke)e.We&&e.We.isFoundDocument()?this.Rt(t,e.We):this.At(t,e.key,e.We);for(const t of e.removedTargetIds)this.At(t,e.key,e.We)}Vt(e){this.forEachTarget(e,t=>{const n=this.ct.get(t);if(n)switch(e.state){case 0:this.dt(t)&&n.et(e.resumeToken);break;case 1:n._t(),n.Ze||n.nt(),n.et(e.resumeToken);break;case 2:n._t(),n.Ze||this.removeTarget(t);break;case 3:this.dt(t)&&(n.ot(),n.et(e.resumeToken));break;case 4:this.dt(t)&&(this.ft(t),n.et(e.resumeToken));break;default:v(56790,{state:e.state})}else T(Ht,`handleTargetChange received targetChange for untracked target ID (${t}) with state (${e.state})`)})}forEachTarget(e,t){e.targetIds.length>0?e.targetIds.forEach(t):this.ct.forEach((n,s)=>{this.dt(s)&&t(s)})}gt(e){var t;return ut(e)?e.getPipelineSourceType()==="documents"&&((t=e.getPipelineDocuments())==null?void 0:t.length)===1:Ba(e)}yt(e){const t=e.targetId,n=e.Ge.count,s=this.wt(t);if(s){const i=s.target;if(this.gt(i))if(n===0){const a=new A(ut(i)?U.fromString(i.getPipelineDocuments()[0]):i.path);this.At(t,a,ae.newNoDocument(a,S.min()))}else I(n===1,20013,"Single document existence filter with count: "+n);else{const a=this.bt(t);if(a!==n){const o=this.St(e),u=o?this.xt(o,e,a):1;if(u!==0){this.ft(t);const c=u===2?"TargetPurposeExistenceFilterMismatchBloom":"TargetPurposeExistenceFilterMismatch";this.Pt=this.Pt.insert(t,c)}}}}}St(e){const t=e.Ge.unchangedNames;if(!t||!t.bits)return null;const{bits:{bitmap:n="",padding:s=0},hashCount:i=0}=t;let a,o;try{a=yt(n).toUint8Array()}catch(u){if(u instanceof ca)return ve("Decoding the base64 bloom filter in existence filter failed ("+u.message+"); ignoring the bloom filter and falling back to full re-query."),null;throw u}try{o=new vs(a,s,i)}catch(u){return ve(u instanceof Xt?"BloomFilter error: ":"Applying bloom filter failed: ",u),null}return o.$e===0?null:o}xt(e,t,n){return t.Ge.count===n-this.Dt(e,t.targetId)?0:2}Dt(e,t){const n=this.ut.getRemoteKeysForTarget(t);let s=0;return n.forEach(i=>{const a=this.ut.vt(),o=`projects/${a.projectId}/databases/${a.database}/documents/${i.path.canonicalString()}`;e.mightContain(o)||(this.At(t,i,null),s++)}),s}Ct(e){const t=new Map;this.ct.forEach((i,a)=>{const o=this.wt(a);if(o){if(i.current&&this.gt(o.target)){const u=ut(o.target)?U.fromString(o.target.getPipelineDocuments()[0]):o.target.path,c=new A(u);this.Ft(c).has(a)||this.Ot(a,c)||this.At(a,c,ae.newNoDocument(c,e))}i.Xe&&(t.set(a,i.tt()),i.nt())}});let n=D();this.Tt.forEach((i,a)=>{let o=!0;a.forEachWhile(u=>{const c=this.wt(u);return!c||c.purpose==="TargetPurposeLimboResolution"||(o=!1,!1)}),o&&(n=n.add(i))}),this.lt.forEach((i,a)=>a.setReadTime(e)),this.ht.forEach((i,a)=>a.setReadTime(e));const s=new Mn(e,t,this.Pt,this.lt,this.ht,n);return this.lt=he(),this.Et=Kn(),this.ht=he(),this.Tt=Kn(),this.Pt=new B(N),s}Rt(e,t){const n=this.ct.get(e);if(!n||!this.dt(e))return void T(Ht,`addDocumentToTarget received document for unknown inactive target (${e})`);const s=this.Ot(e,t.key)?2:0;n.rt(t.key,s),ut(this.wt(e).target)&&this.wt(e).target.getPipelineFlavor()!=="exact"?this.ht=this.ht.insert(t.key,t):this.lt=this.lt.insert(t.key,t),this.Et=this.Et.insert(t.key,this.Ft(t.key).add(e)),this.Tt=this.Tt.insert(t.key,this.Mt(t.key).add(e))}At(e,t,n){const s=this.ct.get(e);s&&this.dt(e)?(this.Ot(e,t)?s.rt(t,1):s.it(t),this.Tt=this.Tt.insert(t,this.Mt(t).delete(e)),this.Tt=this.Tt.insert(t,this.Mt(t).add(e)),n&&(ut(this.wt(e).target)&&this.wt(e).target.getPipelineFlavor()!=="exact"?this.ht=this.ht.insert(t,n):this.lt=this.lt.insert(t,n))):T(Ht,`removeDocumentFromTarget received document for unknown or inactive target (${e})`)}removeTarget(e){this.ct.delete(e)}bt(e){const t=this.ct.get(e);if(!t)return 0;const n=t.tt();return this.ut.getRemoteKeysForTarget(e).size+n.addedDocuments.size-n.removedDocuments.size}st(e){let t=this.ct.get(e);t||(T(Ht,`recordPendingTargetRequest set up tracking for target ID ${e}`),t=new Ci(e),this.ct.set(e,t)),t.st()}Mt(e){let t=this.Tt.get(e);return t||(t=new G(N),this.Tt=this.Tt.insert(e,t)),t}Ft(e){let t=this.Et.get(e);return t||(t=new G(N),this.Et=this.Et.insert(e,t)),t}dt(e){const t=this.wt(e)!==null;return t||T(Ht,"Detected inactive target",e),t}wt(e){const t=this.ct.get(e);return t===void 0||t.Ze?null:this.ut.Nt(e)}ft(e){this.ct.set(e,new Ci(e)),this.ut.getRemoteKeysForTarget(e).forEach(t=>{this.At(e,t,null)})}Ot(e,t){return this.ut.getRemoteKeysForTarget(e).has(t)}}function Kn(){return new B(A.comparator)}function Ni(){return new B(A.comparator)}const gc={asc:"ASCENDING",desc:"DESCENDING"},yc={"<":"LESS_THAN","<=":"LESS_THAN_OR_EQUAL",">":"GREATER_THAN",">=":"GREATER_THAN_OR_EQUAL","==":"EQUAL","!=":"NOT_EQUAL","array-contains":"ARRAY_CONTAINS",in:"IN","not-in":"NOT_IN","array-contains-any":"ARRAY_CONTAINS_ANY"},Ec={and:"AND",or:"OR"};class Tc{constructor(e,t){this.databaseId=e,this.useProto3Json=t}}function Zr(r,e){return r.useProto3Json||_r(e)?e:{value:e}}function on(r,e){return r.useProto3Json?`${new Date(1e3*e.seconds).toISOString().replace(/\.\d*/,"").replace("Z","")}.${("000000000"+e.nanoseconds).slice(-9)}Z`:{seconds:""+e.seconds,nanos:e.nanoseconds}}function As(r){const e=Ye(r);return new L(e.seconds,e.nanos)}function es(r,e){return r.useProto3Json?e.toBase64():e.toUint8Array()}function Jn(r,e){return on(r,e.toTimestamp())}function Ce(r){return I(!!r,49232),S.fromTimestamp(As(r))}function Rs(r,e){return ts(r,e).canonicalString()}function ts(r,e){const t=(function(s){return new U(["projects",s.projectId,"databases",s.database])})(r).child("documents");return e===void 0?t:t.child(e)}function Wa(r){const e=U.fromString(r);return I(Xa(e),10190,{key:e.toString()}),e}function cr(r,e){return Rs(r.databaseId,e.path)}function Br(r,e){const t=Wa(e);if(t.get(1)!==r.databaseId.projectId)throw new w(g.INVALID_ARGUMENT,"Tried to deserialize key from different project: "+t.get(1)+" vs "+r.databaseId.projectId);if(t.get(3)!==r.databaseId.database)throw new w(g.INVALID_ARGUMENT,"Tried to deserialize key from different database: "+t.get(3)+" vs "+r.databaseId.database);return new A(Ha(t))}function Qa(r,e){return Rs(r.databaseId,e)}function wc(r){const e=Wa(r);return e.length===4?U.emptyPath():Ha(e)}function ns(r){return new U(["projects",r.databaseId.projectId,"databases",r.databaseId.database]).canonicalString()}function Ha(r){return I(r.length>4&&r.get(4)==="documents",29091,{key:r.toString()}),r.popFirst(5)}function Di(r,e,t){return{name:cr(r,e),fields:t.value.mapValue.fields}}function Ic(r,e){let t;if("targetChange"in e){e.targetChange;const n=(function(c){return c==="NO_CHANGE"?0:c==="ADD"?1:c==="REMOVE"?2:c==="CURRENT"?3:c==="RESET"?4:v(39313,{state:c})})(e.targetChange.targetChangeType||"NO_CHANGE"),s=e.targetChange.targetIds||[],i=(function(c,l){return c.useProto3Json?(I(l===void 0||typeof l=="string",58123),q.fromBase64String(l||"")):(I(l===void 0||l instanceof Buffer||l instanceof Uint8Array,16193),q.fromUint8Array(l||new Uint8Array))})(r,e.targetChange.resumeToken),a=e.targetChange.cause,o=a&&(function(c){const l=c.code===void 0?g.UNKNOWN:qa(c.code);return new w(l,c.message||"")})(a);t=new Ga(n,s,i,o||null)}else if("documentChange"in e){e.documentChange;const n=e.documentChange;n.document,n.document.name,n.document.updateTime;const s=Br(r,n.document.name),i=Ce(n.document.updateTime),a=n.document.createTime?Ce(n.document.createTime):S.min(),o=new ue({mapValue:{fields:n.document.fields}}),u=ae.newFoundDocument(s,i,a,o),c=n.targetIds||[],l=n.removedTargetIds||[];t=new Yn(c,l,u.key,u)}else if("documentDelete"in e){e.documentDelete;const n=e.documentDelete;n.document;const s=Br(r,n.document),i=n.readTime?Ce(n.readTime):S.min(),a=ae.newNoDocument(s,i),o=n.removedTargetIds||[];t=new Yn([],o,a.key,a)}else if("documentRemove"in e){e.documentRemove;const n=e.documentRemove;n.document;const s=Br(r,n.document),i=n.removedTargetIds||[];t=new Yn([],i,s,null)}else{if(!("filter"in e))return v(11601,{Bt:e});{e.filter;const n=e.filter;n.targetId;const{count:s=0,unchangedNames:i}=n,a=new oc(s,i),o=n.targetId;t=new ja(o,a)}}return t}function Vc(r,e){let t;if(e instanceof kn)t={update:Di(r,e.key,e.value)};else if(e instanceof Ca)t={delete:cr(r,e.key)};else if(e instanceof at)t={update:Di(r,e.key,e.data),updateMask:Dc(e.fieldMask)};else{if(!(e instanceof qu))return v(16599,{Lt:e.type});t={verify:cr(r,e.key)}}return e.fieldTransforms.length>0&&(t.updateTransforms=e.fieldTransforms.map(n=>(function(i,a){const o=a.transform;if(o instanceof yn)return{fieldPath:a.field.canonicalString(),setToServerValue:"REQUEST_TIME"};if(o instanceof En)return{fieldPath:a.field.canonicalString(),appendMissingElements:{values:o.elements}};if(o instanceof Tn)return{fieldPath:a.field.canonicalString(),removeAllFromArray:{values:o.elements}};if(o instanceof wn)return{fieldPath:a.field.canonicalString(),increment:o.De};if(o instanceof ir)return{fieldPath:a.field.canonicalString(),minimum:o.De};if(o instanceof ar)return{fieldPath:a.field.canonicalString(),maximum:o.De};throw v(20930,{transform:a.transform})})(0,n))),e.precondition.isNone||(t.currentDocument=(function(s,i){return i.updateTime!==void 0?{updateTime:Jn(s,i.updateTime)}:i.exists!==void 0?{exists:i.exists}:v(27497)})(r,e.precondition)),t}function vc(r,e){return r&&r.length>0?(I(e!==void 0,14353),r.map(t=>(function(s,i){let a=s.updateTime?Ce(s.updateTime):Ce(i);return a.isEqual(S.min())&&(a=Ce(i)),new Uu(a,s.transformResults||[])})(t,e))):[]}function Ac(r,e){return{documents:[Qa(r,e.path)]}}function Rc(r,e){const t={structuredQuery:{}},n=e.path;let s;e.collectionGroup!==null?(s=n,t.structuredQuery.from=[{collectionId:e.collectionGroup,allDescendants:!0}]):(s=n.popLast(),t.structuredQuery.from=[{collectionId:n.lastSegment()}]),t.parent=Qa(r,s);const i=(function(c){if(c.length!==0)return Ja(De.create(c,"and"))})(e.filters);i&&(t.structuredQuery.where=i);const a=(function(c){if(c.length!==0)return c.map(l=>(function(d){return{field:bt(d.field),direction:Sc(d.dir)}})(l))})(e.orderBy);a&&(t.structuredQuery.orderBy=a);const o=Zr(r,e.limit);return o!==null&&(t.structuredQuery.limit=o),e.startAt&&(t.structuredQuery.startAt=(function(c){return{before:c.inclusive,values:c.position}})(e.startAt)),e.endAt&&(t.structuredQuery.endAt=(function(c){return{before:!c.inclusive,values:c.position}})(e.endAt)),{$t:t,parent:s}}function Pc(r){let e=wc(r.parent);const t=r.structuredQuery,n=t.from?t.from.length:0;let s=null;if(n>0){I(n===1,65062);const l=t.from[0];l.allDescendants?s=l.collectionId:e=e.child(l.collectionId)}let i=[];t.where&&(i=(function(h){const d=Ya(h);return d instanceof De&&ka(d)?d.getFilters():[d]})(t.where));let a=[];t.orderBy&&(a=(function(h){return h.map(d=>(function(y){return new ur(xt(y.field),(function(P){switch(P){case"ASCENDING":return"asc";case"DESCENDING":return"desc";default:return}})(y.direction))})(d))})(t.orderBy));let o=null;t.limit&&(o=(function(h){let d;return d=typeof h=="object"?h.value:h,_r(d)?null:d})(t.limit));let u=null;t.startAt&&(u=(function(h){const d=!!h.before,_=h.values||[];return new or(_,d)})(t.startAt));let c=null;return t.endAt&&(c=(function(h){const d=!h.before,_=h.values||[];return new or(_,d)})(t.endAt)),tc(e,s,a,i,o,"F",u,c)}function bc(r,e){const t=(function(s){switch(s){case"TargetPurposeListen":return null;case"TargetPurposeExistenceFilterMismatch":return"existence-filter-mismatch";case"TargetPurposeExistenceFilterMismatchBloom":return"existence-filter-mismatch-bloom";case"TargetPurposeLimboResolution":return"limbo-document";default:return v(28987,{purpose:s})}})(e.purpose);return t==null?null:{"goog-listen-tags":t}}function xc(r,e){return{structuredPipeline:{pipeline:{stages:e.stages.map(t=>t._toProto(r))}}}}function Ya(r){return r.unaryFilter!==void 0?(function(t){switch(t.unaryFilter.op){case"IS_NAN":const n=xt(t.unaryFilter.field);return Q.create(n,"==",{doubleValue:NaN});case"IS_NULL":const s=xt(t.unaryFilter.field);return Q.create(s,"==",{nullValue:"NULL_VALUE"});case"IS_NOT_NAN":const i=xt(t.unaryFilter.field);return Q.create(i,"!=",{doubleValue:NaN});case"IS_NOT_NULL":const a=xt(t.unaryFilter.field);return Q.create(a,"!=",{nullValue:"NULL_VALUE"});case"OPERATOR_UNSPECIFIED":return v(61313);default:return v(60726)}})(r):r.fieldFilter!==void 0?(function(t){return Q.create(xt(t.fieldFilter.field),(function(s){switch(s){case"EQUAL":return"==";case"NOT_EQUAL":return"!=";case"GREATER_THAN":return">";case"GREATER_THAN_OR_EQUAL":return">=";case"LESS_THAN":return"<";case"LESS_THAN_OR_EQUAL":return"<=";case"ARRAY_CONTAINS":return"array-contains";case"IN":return"in";case"NOT_IN":return"not-in";case"ARRAY_CONTAINS_ANY":return"array-contains-any";case"OPERATOR_UNSPECIFIED":return v(58110);default:return v(50506)}})(t.fieldFilter.op),t.fieldFilter.value)})(r):r.compositeFilter!==void 0?(function(t){return De.create(t.compositeFilter.filters.map(n=>Ya(n)),(function(s){switch(s){case"AND":return"and";case"OR":return"or";default:return v(1026)}})(t.compositeFilter.op))})(r):v(30097,{filter:r})}function Sc(r){return gc[r]}function Cc(r){return yc[r]}function Nc(r){return Ec[r]}function bt(r){return{fieldPath:r.canonicalString()}}function xt(r){return Ee.fromServerFormat(r.fieldPath)}function Ja(r){return r instanceof Q?(function(t){if(t.op==="=="){if(Z(t.value))return{unaryFilter:{field:bt(t.field),op:"IS_NAN"}};if(ye(t.value))return{unaryFilter:{field:bt(t.field),op:"IS_NULL"}}}else if(t.op==="!="){if(Z(t.value))return{unaryFilter:{field:bt(t.field),op:"IS_NOT_NAN"}};if(ye(t.value))return{unaryFilter:{field:bt(t.field),op:"IS_NOT_NULL"}}}return{fieldFilter:{field:bt(t.field),op:Cc(t.op),value:t.value}}})(r):r instanceof De?(function(t){const n=t.getFilters().map(s=>Ja(s));return n.length===1?n[0]:{compositeFilter:{op:Nc(t.op),filters:n}}})(r):v(54877,{filter:r})}function Dc(r){const e=[];return r.fields.forEach(t=>e.push(t.canonicalString())),{fieldPaths:e}}function Xa(r){return r.length>=4&&r.get(0)==="projects"&&r.get(2)==="databases"}function Za(r){return!!r&&typeof r._toProto=="function"&&r._protoValueType==="ProtoValue"}function Vn(r,e){const t={fields:{}};return e.forEach((n,s)=>{if(typeof s!="string")throw new Error(`Cannot encode map with non-string key: ${s}`);t.fields[s]=n._toProto(r)}),{mapValue:t}}function lr(r){return{stringValue:r}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function Vr(r){return new Tc(r,!0)}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ps{constructor(e){this.value=e}isEqual(e){return this.value===e.value}}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class bs{constructor(e,t){if(this.seconds=e,this.increment=t,!Number.isInteger(e)||e<0||e>4294967295)throw new Error("BsonTimestamp 'seconds' must be in the range of a 32-bit unsigned integer (0-4294967295).");if(!Number.isInteger(t)||t<0||t>4294967295)throw new Error("BsonTimestamp 'increment' must be in the range of a 32-bit unsigned integer (0-4294967295).")}isEqual(e){return this.seconds===e.seconds&&this.increment===e.increment}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class _e{constructor(e,t=0){if(this.subtype=t,!Number.isInteger(t)||t<0||t>255)throw new w(g.INVALID_ARGUMENT,"The subtype for Bytes must be a value in the inclusive [0, 255] range.");this._byteString=e}static fromBase64String(e,t=0){try{return new _e(q.fromBase64String(e),t)}catch(n){throw new w(g.INVALID_ARGUMENT,"Failed to construct data from Base64 string: "+n)}}static fromUint8Array(e,t=0){return new _e(q.fromUint8Array(e),t)}toBase64(){return this._byteString.toBase64()}toUint8Array(){return this._byteString.toUint8Array()}get data(){return this.toUint8Array()}toString(){return"Bytes(base64: "+this.toBase64()+", subtype: "+this.subtype+")"}isEqual(e){return this.subtype===e.subtype&&this._byteString.isEqual(e._byteString)}toJSON(){const e={type:_e._jsonSchemaVersion,bytes:this.toBase64()};return this.subtype!==0&&(e.subtype=this.subtype),e}static fromJSON(e){if(Nn(e,_e._jsonSchema)){const t=e.subtype??0;return _e.fromBase64String(e.bytes,t)}}}_e._jsonSchemaVersion="firestore/bytes/1.0",_e._jsonSchema={type:z("string",_e._jsonSchemaVersion),bytes:z("string"),subtype:{...z("number"),optional:!0}};/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class xs{constructor(e){this.stringValue=e,this.value=V.fromString(e)}isEqual(e){return!(!this.value.ue()||!e.value.ue())||this.value.compareTo(e.value)===0}toJSON(){return{kt:{stringValue:this.stringValue}}}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class vr{constructor(...e){for(let t=0;t<e.length;++t)if(e[t].length===0)throw new w(g.INVALID_ARGUMENT,"Invalid field name at argument $(i + 1). Field names must not be empty.");this._internalPath=new Ee(e)}isEqual(e){return this._internalPath.isEqual(e._internalPath)}}function kc(){return new vr(kt)}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ar{constructor(e){this._methodName=e}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ne{constructor(e,t){if(!isFinite(e)||e<-90||e>90)throw new w(g.INVALID_ARGUMENT,"Latitude must be a number between -90 and 90, but was: "+e);if(!isFinite(t)||t<-180||t>180)throw new w(g.INVALID_ARGUMENT,"Longitude must be a number between -180 and 180, but was: "+t);this._lat=e,this._long=t}get latitude(){return this._lat}get longitude(){return this._long}isEqual(e){return this._lat===e._lat&&this._long===e._long}_compareTo(e){return N(this._lat,e._lat)||N(this._long,e._long)}toJSON(){return{latitude:this._lat,longitude:this._long,type:Ne._jsonSchemaVersion}}static fromJSON(e){if(Nn(e,Ne._jsonSchema))return new Ne(e.latitude,e.longitude)}}Ne._jsonSchemaVersion="firestore/geoPoint/1.0",Ne._jsonSchema={type:z("string",Ne._jsonSchemaVersion),latitude:z("number"),longitude:z("number")};/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ss{constructor(e){this.value=e}isEqual(e){return this.value===e.value}}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Oe{constructor(){this.type="MaxKey"}static instance(){return Oe.MAX_KEY_VALUE_INSTANCE||(Oe.MAX_KEY_VALUE_INSTANCE=new Oe),Oe.MAX_KEY_VALUE_INSTANCE}}Oe.MAX_KEY_VALUE_INSTANCE=null;/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ue{constructor(){this.type="MinKey"}static instance(){return Ue.MIN_KEY_VALUE_INSTANCE||(Ue.MIN_KEY_VALUE_INSTANCE=new Ue),Ue.MIN_KEY_VALUE_INSTANCE}}Ue.MIN_KEY_VALUE_INSTANCE=null;/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ie{constructor(e){this.uid=e}isAuthenticated(){return this.uid!=null}toKey(){return this.isAuthenticated()?"uid:"+this.uid:"anonymous-user"}isEqual(e){return e.uid===this.uid}}ie.UNAUTHENTICATED=new ie(null),ie.GOOGLE_CREDENTIALS=new ie("google-credentials-uid"),ie.FIRST_PARTY=new ie("first-party-uid"),ie.MOCK_USER=new ie("mock-user");/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class We{constructor(){this.promise=new Promise((e,t)=>{this.resolve=e,this.reject=t})}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class eo{constructor(e,t){this.user=t,this.type="OAuth",this.headers=new Map,this.headers.set("Authorization",`Bearer ${e}`)}}class Mc{getToken(){return Promise.resolve(null)}invalidateToken(){}start(e,t){e.enqueueRetryable(()=>t(ie.UNAUTHENTICATED))}shutdown(){}}class Lc{constructor(e){this.token=e,this.changeListener=null}getToken(){return Promise.resolve(this.token)}invalidateToken(){}start(e,t){this.changeListener=t,e.enqueueRetryable(()=>t(this.token.user))}shutdown(){this.changeListener=null}}class Oc{constructor(e){this.Qt=e,this.currentUser=ie.UNAUTHENTICATED,this.qt=0,this.forceRefresh=!1,this.auth=null}start(e,t){I(this.Kt===void 0,42304);let n=this.qt;const s=u=>this.qt!==n?(n=this.qt,t(u)):Promise.resolve();let i=new We;this.Kt=()=>{this.qt++,this.currentUser=this.Wt(),i.resolve(),i=new We,e.enqueueRetryable(()=>s(this.currentUser))};const a=()=>{const u=i;e.enqueueRetryable(async()=>{await u.promise,await s(this.currentUser)})},o=u=>{T("FirebaseAuthCredentialsProvider","Auth detected"),this.auth=u,this.Kt&&(this.auth.addAuthTokenListener(this.Kt),a())};this.Qt.onInit(u=>o(u)),setTimeout(()=>{if(!this.auth){const u=this.Qt.getImmediate({optional:!0});u?o(u):(T("FirebaseAuthCredentialsProvider","Auth not yet detected"),i.resolve(),i=new We)}},0),a()}getToken(){const e=this.qt,t=this.forceRefresh;return this.forceRefresh=!1,this.auth?this.auth.getToken(t).then(n=>this.qt!==e?(T("FirebaseAuthCredentialsProvider","getToken aborted due to token change."),this.getToken()):n?(I(typeof n.accessToken=="string",31837,{Gt:n}),new eo(n.accessToken,this.currentUser)):null):Promise.resolve(null)}invalidateToken(){this.forceRefresh=!0}shutdown(){this.auth&&this.Kt&&this.auth.removeAuthTokenListener(this.Kt),this.Kt=void 0}Wt(){const e=this.auth&&this.auth.getUid();return I(e===null||typeof e=="string",2055,{jt:e}),new ie(e)}}class Uc{constructor(e,t,n){this.zt=e,this.Ht=t,this.Jt=n,this.type="FirstParty",this.user=ie.FIRST_PARTY,this.Yt=new Map}Zt(){return this.Jt?this.Jt():null}get headers(){this.Yt.set("X-Goog-AuthUser",this.zt);const e=this.Zt();return e&&this.Yt.set("Authorization",e),this.Ht&&this.Yt.set("X-Goog-Iam-Authorization-Token",this.Ht),this.Yt}}class Fc{constructor(e,t,n){this.zt=e,this.Ht=t,this.Jt=n}getToken(){return Promise.resolve(new Uc(this.zt,this.Ht,this.Jt))}start(e,t){e.enqueueRetryable(()=>t(ie.FIRST_PARTY))}shutdown(){}invalidateToken(){}}class ki{constructor(e){this.value=e,this.type="AppCheck",this.headers=new Map,e&&e.length>0&&this.headers.set("x-firebase-appcheck",this.value)}}class Bc{constructor(e,t){this.Xt=t,this.forceRefresh=!1,this.appCheck=null,this.en=null,this.tn=null,tu(e)&&e.settings.appCheckToken&&(this.tn=e.settings.appCheckToken)}start(e,t){I(this.Kt===void 0,3512);const n=i=>{if(i.error!=null)return T("FirebaseAppCheckTokenProvider",`Error getting App Check token; keeping existing streams until App Check provides a valid token. Error: ${i.error.message}`),Promise.resolve();const a=i.token!==this.en;return this.en=i.token,T("FirebaseAppCheckTokenProvider",`Received ${a?"new":"existing"} token.`),a?t(i.token):Promise.resolve()};this.Kt=i=>{e.enqueueRetryable(()=>n(i))};const s=i=>{T("FirebaseAppCheckTokenProvider","AppCheck detected"),this.appCheck=i,this.Kt&&this.appCheck.addTokenListener(this.Kt)};this.Xt.onInit(i=>s(i)),setTimeout(()=>{if(!this.appCheck){const i=this.Xt.getImmediate({optional:!0});i?s(i):T("FirebaseAppCheckTokenProvider","AppCheck not yet detected")}},0)}getToken(){if(this.tn)return Promise.resolve(new ki(this.tn));const e=this.forceRefresh;return this.forceRefresh=!1,this.appCheck?this.appCheck.getToken(e).then(t=>t?(I(typeof t.token=="string",44558,{tokenResult:t}),t.error==null&&(this.en=t.token),new ki(t.token)):null):Promise.resolve(null)}invalidateToken(){this.forceRefresh=!0}shutdown(){this.appCheck&&this.Kt&&this.appCheck.removeTokenListener(this.Kt),this.Kt=void 0}}function to(r){const e={};return r.timeoutSeconds!==void 0&&(e.timeoutSeconds=r.timeoutSeconds),e}/**
 * @license
 * Copyright 2019 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class qc{nn(e){}shutdown(){}}/**
 * @license
 * Copyright 2019 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Mi="ConnectivityMonitor";class Li{constructor(){this.rn=()=>this.sn(),this._n=()=>this.an(),this.un=[],this.cn()}nn(e){this.un.push(e)}shutdown(){window.removeEventListener("online",this.rn),window.removeEventListener("offline",this._n)}cn(){window.addEventListener("online",this.rn),window.addEventListener("offline",this._n)}sn(){T(Mi,"Network connectivity changed: AVAILABLE");for(const e of this.un)e(0)}an(){T(Mi,"Network connectivity changed: UNAVAILABLE");for(const e of this.un)e(1)}static En(){return typeof window<"u"&&window.addEventListener!==void 0&&window.removeEventListener!==void 0}}/**
 * @license
 * Copyright 2023 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */let jn=null;function rs(){return jn===null?jn=(function(){return 268435456+Math.round(2147483648*Math.random())})():jn++,"0x"+jn.toString(16)}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const qr="RestConnection",$c={BatchGetDocuments:"batchGet",Commit:"commit",RunQuery:"runQuery",RunAggregationQuery:"runAggregationQuery",ExecutePipeline:"executePipeline"};class zc{get hn(){return!1}constructor(e){this.databaseInfo=e,this.databaseId=e.databaseId;const t=e.ssl?"https":"http",n=encodeURIComponent(this.databaseId.projectId),s=encodeURIComponent(this.databaseId.database);this.Tn=t+"://"+e.host,this.Pn=`projects/${n}/databases/${s}`,this.In=this.databaseId.database===Zn?`project_id=${n}`:`project_id=${n}&database_id=${s}`}Rn(e,t,n,s,i){const a=rs(),o=this.An(e,t.toUriEncodedString());T(qr,`Sending RPC '${e}' ${a}:`,o,n);const u={"google-cloud-resource-prefix":this.Pn,"x-goog-request-params":this.In};this.Vn(u,s,i);const{host:c}=new URL(o),l=aa(c);return this.dn(e,o,u,n,l).then(h=>(T(qr,`Received RPC '${e}' ${a}: `,h),h),h=>{throw ve(qr,`RPC '${e}' ${a} failed with error: `,h,"url: ",o,"request:",n),h})}fn(e,t,n,s,i,a){return this.Rn(e,t,n,s,i)}Vn(e,t,n){if(e["X-Goog-Api-Client"]=(function(){return"gl-js/ fire/"+qt})(),e["Content-Type"]="text/plain",this.databaseInfo.appId&&(e["X-Firebase-GMPID"]=this.databaseInfo.appId),t&&t.headers.forEach((s,i)=>e[i]=s),n&&n.headers.forEach((s,i)=>e[i]=s),this.databaseInfo._customHeaders)for(const s of Object.keys(this.databaseInfo._customHeaders))e[s]=this.databaseInfo._customHeaders[s]}An(e,t){const n=$c[e];let s=`${this.Tn}/v1/${t}:${n}`;return this.databaseInfo.apiKey&&(s=`${s}?key=${encodeURIComponent(this.databaseInfo.apiKey)}`),s}terminate(){}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Kc{constructor(e){this.mn=e.mn,this.pn=e.pn}gn(e){this.yn=e}wn(e){this.bn=e}Sn(e){this.xn=e}onMessage(e){this.vn=e}close(){this.pn()}send(e){this.mn(e)}Dn(){this.yn()}Cn(){this.bn()}Fn(e){this.xn(e)}On(e){this.vn(e)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const se="WebChannelConnection",Yt=(r,e,t)=>{r.listen(e,n=>{try{t(n)}catch(s){setTimeout(()=>{throw s},0)}})};class Nt extends zc{constructor(e){super(e),this.Mn=[],this.forceLongPolling=e.forceLongPolling,this.autoDetectLongPolling=e.autoDetectLongPolling,this.useFetchStreams=e.useFetchStreams,this.longPollingOptions=e.longPollingOptions}static Nn(){if(!Nt.Bn){const e=pu();Yt(e,_u.STAT_EVENT,t=>{t.stat===li.PROXY?T(se,"STAT_EVENT: detected buffering proxy"):t.stat===li.NOPROXY&&T(se,"STAT_EVENT: detected no buffering proxy")}),Nt.Bn=!0}}dn(e,t,n,s,i){const a=rs();return new Promise((o,u)=>{const c=new gu;c.setWithCredentials(!0),c.listenOnce(yu.COMPLETE,()=>{try{switch(c.getLastErrorCode()){case Ur.NO_ERROR:const h=c.getResponseJson();T(se,`XHR for RPC '${e}' ${a} received:`,JSON.stringify(h)),o(h);break;case Ur.TIMEOUT:T(se,`RPC '${e}' ${a} timed out`),u(new w(g.DEADLINE_EXCEEDED,"Request time out"));break;case Ur.HTTP_ERROR:const d=c.getStatus();if(T(se,`RPC '${e}' ${a} failed with status:`,d,"response text:",c.getResponseText()),d>0){let _=c.getResponseJson();Array.isArray(_)&&(_=_[0]);const y=_==null?void 0:_.error;if(y&&y.status&&y.message){const x=(function(k){const O=k.toLowerCase().replace(/_/g,"-");return Object.values(g).indexOf(O)>=0?O:g.UNKNOWN})(y.status);u(new w(x,y.message))}else u(new w(g.UNKNOWN,"Server responded with status "+c.getStatus()))}else u(new w(g.UNAVAILABLE,"Connection failed."));break;default:v(9055,{Ln:e,streamId:a,$n:c.getLastErrorCode(),Un:c.getLastError()})}}finally{T(se,`RPC '${e}' ${a} completed.`)}});const l=JSON.stringify(s);T(se,`RPC '${e}' ${a} sending request:`,s),c.send(t,"POST",l,n,15)})}kn(e,t,n){const s=rs(),i=[this.Tn,"/","google.firestore.v1.Firestore","/",e,"/channel"],a=this.createWebChannelTransport(),o={httpSessionIdParam:"gsessionid",initMessageHeaders:{},messageUrlParams:{database:`projects/${this.databaseId.projectId}/databases/${this.databaseId.database}`},sendRawJson:!0,supportsCrossDomainXhr:!0,internalChannelParams:{forwardChannelRequestTimeoutMs:6e5},forceLongPolling:this.forceLongPolling,detectBufferingProxy:this.autoDetectLongPolling},u=this.longPollingOptions.timeoutSeconds;u!==void 0&&(o.longPollingTimeout=Math.round(1e3*u)),this.useFetchStreams&&(o.useFetchStreams=!0),this.Vn(o.initMessageHeaders,t,n),o.encodeInitMessageHeaders=!0;const c=i.join("");T(se,`Creating RPC '${e}' stream ${s}: ${c}`,o);const l=a.createWebChannel(c,o);this.Qn(l);let h=!1,d=!1;const _=new Kc({mn:y=>{d?T(se,`Not sending because RPC '${e}' stream ${s} is closed:`,y):(h||(T(se,`Opening RPC '${e}' stream ${s} transport.`),l.open(),h=!0),T(se,`RPC '${e}' stream ${s} sending:`,y),l.send(y))},pn:()=>l.close()});return Yt(l,qn.EventType.OPEN,()=>{d||(T(se,`RPC '${e}' stream ${s} transport opened.`),_.Dn())}),Yt(l,qn.EventType.CLOSE,()=>{d||(d=!0,T(se,`RPC '${e}' stream ${s} transport closed`),_.Fn(),this.qn(l))}),Yt(l,qn.EventType.ERROR,y=>{d||(d=!0,ve(se,`RPC '${e}' stream ${s} transport errored. Name:`,y.name,"Message:",y.message),_.Fn(new w(g.UNAVAILABLE,"The operation could not be completed")))}),Yt(l,qn.EventType.MESSAGE,y=>{var x;if(!d){const P=y.data[0];I(!!P,16349);const k=P,O=(k==null?void 0:k.error)||((x=k[0])==null?void 0:x.error);if(O){T(se,`RPC '${e}' stream ${s} received error:`,O);const re=O.status;let Ke=(function(vt){const Qt=K[vt];if(Qt!==void 0)return qa(Qt)})(re),Ae=O.message;re==="NOT_FOUND"&&Ae.includes("database")&&Ae.includes("does not exist")&&Ae.includes(this.databaseId.database)&&ve(`Database '${this.databaseId.database}' not found. Please check your project configuration.`),Ke===void 0&&(Ke=g.INTERNAL,Ae="Unknown error status: "+re+" with message "+O.message),d=!0,_.Fn(new w(Ke,Ae)),l.close()}else T(se,`RPC '${e}' stream ${s} received:`,P),_.On(P)}}),Nt.Nn(),setTimeout(()=>{_.Cn()},0),_}terminate(){this.Mn.forEach(e=>e.close()),this.Mn=[]}Qn(e){this.Mn.push(e)}qn(e){this.Mn=this.Mn.filter(t=>t===e)}Vn(e,t,n){super.Vn(e,t,n),this.databaseInfo.apiKey&&(e["x-goog-api-key"]=this.databaseInfo.apiKey)}createWebChannelTransport(){return Eu()}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function jc(r){return new Nt(r)}Nt.Bn=!1;class no{constructor(e,t,n=1e3,s=1.5,i=6e4){this.Kn=e,this.timerId=t,this.Wn=n,this.Gn=s,this.jn=i,this.zn=0,this.Hn=null,this.Jn=Date.now(),this.reset()}reset(){this.zn=0}Yn(){this.zn=this.jn}Zn(e){this.cancel();const t=Math.floor(this.zn+this.Xn()),n=Math.max(0,Date.now()-this.Jn),s=Math.max(0,t-n);s>0&&T("ExponentialBackoff",`Backing off for ${s} ms (base delay: ${this.zn} ms, delay with jitter: ${t} ms, last attempt: ${n} ms ago)`),this.Hn=this.Kn.enqueueAfterDelay(this.timerId,s,()=>(this.Jn=Date.now(),e())),this.zn*=this.Gn,this.zn<this.Wn&&(this.zn=this.Wn),this.zn>this.jn&&(this.zn=this.jn)}er(){this.Hn!==null&&(this.Hn.skipDelay(),this.Hn=null)}cancel(){this.Hn!==null&&(this.Hn.cancel(),this.Hn=null)}Xn(){return(Math.random()-.5)*this.zn}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Oi="PersistentStream";class ro{constructor(e,t,n,s,i,a,o,u){this.Kn=e,this.tr=n,this.nr=s,this.connection=i,this.authCredentialsProvider=a,this.appCheckCredentialsProvider=o,this.listener=u,this.state=0,this.rr=0,this.ir=null,this.sr=null,this.stream=null,this._r=0,this.ar=new no(e,t)}ur(){return this.state===1||this.state===5||this.cr()}cr(){return this.state===2||this.state===3}start(){this._r=0,this.state!==4?this.auth():this.lr()}async stop(){this.ur()&&await this.close(0)}Er(){this.state=0,this.ar.reset()}hr(){this.cr()&&this.ir===null&&(this.ir=this.Kn.enqueueAfterDelay(this.tr,6e4,()=>this.Tr()))}Pr(e){this.Ir(),this.stream.send(e)}async Tr(){if(this.cr())return this.close(0)}Ir(){this.ir&&(this.ir.cancel(),this.ir=null)}Rr(){this.sr&&(this.sr.cancel(),this.sr=null)}async close(e,t){this.Ir(),this.Rr(),this.ar.cancel(),this.rr++,e!==4?this.ar.reset():t&&t.code===g.RESOURCE_EXHAUSTED?(qe(t.toString()),qe("Using maximum backoff delay to prevent overloading the backend."),this.ar.Yn()):t&&t.code===g.UNAUTHENTICATED&&this.state!==3&&(this.authCredentialsProvider.invalidateToken(),this.appCheckCredentialsProvider.invalidateToken()),this.stream!==null&&(this.Ar(),this.stream.close(),this.stream=null),this.state=e,await this.listener.Sn(t)}Ar(){}auth(){this.state=1;const e=this.Vr(this.rr),t=this.rr;Promise.all([this.authCredentialsProvider.getToken(),this.appCheckCredentialsProvider.getToken()]).then(([n,s])=>{this.rr===t&&this.dr(n,s)},n=>{e(()=>{const s=new w(g.UNKNOWN,"Fetching auth token failed: "+n.message);return this.mr(s)})})}dr(e,t){const n=this.Vr(this.rr);this.stream=this.pr(e,t),this.stream.gn(()=>{n(()=>this.listener.gn())}),this.stream.wn(()=>{n(()=>(this.state=2,this.sr=this.Kn.enqueueAfterDelay(this.nr,1e4,()=>(this.cr()&&(this.state=3),Promise.resolve())),this.listener.wn()))}),this.stream.Sn(s=>{n(()=>this.mr(s))}),this.stream.onMessage(s=>{n(()=>++this._r===1?this.gr(s):this.onNext(s))})}lr(){this.state=5,this.ar.Zn(async()=>{this.state=0,this.start()})}mr(e){return T(Oi,`close with error: ${e}`),this.stream=null,this.close(4,e)}Vr(e){return t=>{this.Kn.enqueueAndForget(()=>this.rr===e?t():(T(Oi,"stream callback skipped by getCloseGuardedDispatcher."),Promise.resolve()))}}}class Gc extends ro{constructor(e,t,n,s,i,a){super(e,"listen_stream_connection_backoff","listen_stream_idle","health_check_timeout",t,n,s,a),this.serializer=i}pr(e,t){return this.connection.kn("Listen",e,t)}gr(e){return this.onNext(e)}onNext(e){this.ar.reset();const t=Ic(this.serializer,e),n=(function(i){if(!("targetChange"in i))return S.min();const a=i.targetChange;return a.targetIds&&a.targetIds.length?S.min():a.readTime?Ce(a.readTime):S.min()})(e);return this.listener.yr(t,n)}wr(e){const t={};t.database=ns(this.serializer),t.addTarget=(function(i,a){let o;const u=a.target;if(o=ut(u)?{pipelineQuery:xc(i,u)}:Ba(u)?{documents:Ac(i,u)}:{query:Rc(i,u).$t},o.targetId=a.targetId,a.resumeToken.approximateByteSize()>0){o.resumeToken=es(i,a.resumeToken);const c=Zr(i,a.expectedCount);c!==null&&(o.expectedCount=c)}else if(a.snapshotVersion.compareTo(S.min())>0){o.readTime=on(i,a.snapshotVersion.toTimestamp());const c=Zr(i,a.expectedCount);c!==null&&(o.expectedCount=c)}return o})(this.serializer,e);const n=bc(this.serializer,e);n&&(t.labels=n),this.Pr(t)}br(e){const t={};t.database=ns(this.serializer),t.removeTarget=e,this.Pr(t)}}class Wc extends ro{constructor(e,t,n,s,i,a){super(e,"write_stream_connection_backoff","write_stream_idle","health_check_timeout",t,n,s,a),this.serializer=i}get Sr(){return this._r>0}start(){this.lastStreamToken=void 0,super.start()}Ar(){this.Sr&&this.vr([])}pr(e,t){return this.connection.kn("Write",e,t)}gr(e){return I(!!e.streamToken,31322),this.lastStreamToken=e.streamToken,I(!e.writeResults||e.writeResults.length===0,55816),this.listener.Dr()}onNext(e){I(!!e.streamToken,12678),this.lastStreamToken=e.streamToken,this.ar.reset();const t=vc(e.writeResults,e.commitTime),n=Ce(e.commitTime);return this.listener.Cr(n,t)}Fr(){const e={};e.database=ns(this.serializer),this.Pr(e)}vr(e){const t={streamToken:this.lastStreamToken,writes:e.map(n=>Vc(this.serializer,n))};this.Pr(t)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Qc{}class Hc extends Qc{constructor(e,t,n,s){super(),this.authCredentials=e,this.appCheckCredentials=t,this.connection=n,this.serializer=s,this.Or=!1}Mr(){if(this.Or)throw new w(g.FAILED_PRECONDITION,"The client has already been terminated.")}Rn(e,t,n,s){return this.Mr(),Promise.all([this.authCredentials.getToken(),this.appCheckCredentials.getToken()]).then(([i,a])=>this.connection.Rn(e,ts(t,n),s,i,a)).catch(i=>{throw i.name==="FirebaseError"?(i.code===g.UNAUTHENTICATED&&(this.authCredentials.invalidateToken(),this.appCheckCredentials.invalidateToken()),i):new w(g.UNKNOWN,i.toString())})}fn(e,t,n,s,i){return this.Mr(),Promise.all([this.authCredentials.getToken(),this.appCheckCredentials.getToken()]).then(([a,o])=>this.connection.fn(e,ts(t,n),s,a,o,i)).catch(a=>{throw a.name==="FirebaseError"?(a.code===g.UNAUTHENTICATED&&(this.authCredentials.invalidateToken(),this.appCheckCredentials.invalidateToken()),a):new w(g.UNKNOWN,a.toString())})}terminate(){this.Or=!0,this.connection.terminate()}}function Yc(r,e,t,n){return new Hc(r,e,t,n)}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Jc="ComponentProvider",Ui=new Map;function Xc(r,e,t,n,s){return new xu(r,e,t,s.host,s.ssl,s.experimentalForceLongPolling,s.experimentalAutoDetectLongPolling,to(s.experimentalLongPollingOptions),s.useFetchStreams,s.isUsingEmulator,n,s._customHeaders,s.grpcFlowControlWindow)}/**
 * @license
 * Copyright 2018 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Fi={didRun:!1,sequenceNumbersCollected:0,targetsRemoved:0,documentsRemoved:0},so=41943040;class ce{static withCacheSize(e){return new ce(e,ce.DEFAULT_COLLECTION_PERCENTILE,ce.DEFAULT_MAX_SEQUENCE_NUMBERS_TO_COLLECT)}constructor(e,t,n){this.cacheSizeCollectionThreshold=e,this.percentileToCollect=t,this.maximumSequenceNumbersToCollect=n}}ce.DEFAULT_COLLECTION_PERCENTILE=10,ce.DEFAULT_MAX_SEQUENCE_NUMBERS_TO_COLLECT=1e3,ce.DEFAULT=new ce(so,ce.DEFAULT_COLLECTION_PERCENTILE,ce.DEFAULT_MAX_SEQUENCE_NUMBERS_TO_COLLECT),ce.DISABLED=new ce(-1,0,0);/**
 * @license
 * Copyright 2018 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Rr{constructor(e,t){this.previousValue=e,t&&(t.sequenceNumberHandler=n=>this.Nr(n),this.Br=n=>t.writeSequenceNumber(n))}Nr(e){return this.previousValue=Math.max(e,this.previousValue),this.previousValue}next(){const e=++this.previousValue;return this.Br&&this.Br(e),e}}Rr.Lr=-1;/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Zc="The current tab is not in the required state to perform this operation. It might be necessary to refresh the browser tab.";class el{constructor(){this.onCommittedListeners=[]}addOnCommittedListener(e){this.onCommittedListeners.push(e)}raiseOnCommittedEvent(){this.onCommittedListeners.forEach(e=>e())}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */async function $t(r){if(r.code!==g.FAILED_PRECONDITION||r.message!==Zc)throw r;T("LocalStore","Unexpectedly lost primary lease")}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class p{constructor(e){this.nextCallback=null,this.catchCallback=null,this.result=void 0,this.error=void 0,this.isDone=!1,this.callbackAttached=!1,e(t=>{this.isDone=!0,this.result=t,this.nextCallback&&this.nextCallback(t)},t=>{this.isDone=!0,this.error=t,this.catchCallback&&this.catchCallback(t)})}catch(e){return this.next(void 0,e)}next(e,t){return this.callbackAttached&&v(59440),this.callbackAttached=!0,this.isDone?this.error?this.wrapFailure(t,this.error):this.wrapSuccess(e,this.result):new p((n,s)=>{this.nextCallback=i=>{this.wrapSuccess(e,i).next(n,s)},this.catchCallback=i=>{this.wrapFailure(t,i).next(n,s)}})}toPromise(){return new Promise((e,t)=>{this.next(e,t)})}wrapUserFunction(e){try{const t=e();return t instanceof p?t:p.resolve(t)}catch(t){return p.reject(t)}}wrapSuccess(e,t){return e?this.wrapUserFunction(()=>e(t)):p.resolve(t)}wrapFailure(e,t){return e?this.wrapUserFunction(()=>e(t)):p.reject(t)}static resolve(e){return new p((t,n)=>{t(e)})}static reject(e){return new p((t,n)=>{n(e)})}static waitFor(e){return new p((t,n)=>{let s=0,i=0,a=!1;e.forEach(o=>{++s,o.next(()=>{++i,a&&i===s&&t()},u=>n(u))}),a=!0,i===s&&t()})}static or(e){let t=p.resolve(!1);for(const n of e)t=t.next(s=>s?p.resolve(s):n());return t}static forEach(e,t){const n=[];return e.forEach((s,i)=>{n.push(t.call(this,s,i))}),this.waitFor(n)}static mapArray(e,t){return new p((n,s)=>{const i=e.length,a=new Array(i);let o=0;for(let u=0;u<i;u++){const c=u;t(e[c]).next(l=>{a[c]=l,++o,o===i&&n(a)},l=>s(l))}})}static doWhile(e,t){return new p((n,s)=>{const i=()=>{e()===!0?t().next(()=>{i()},s):n()};i()})}}function tl(r){const e=r.match(/Android ([\d.]+)/i),t=e?e[1].split(".").slice(0,2).join("."):"-1";return Number(t)}function zt(r){return r.name==="IndexedDbTransactionError"}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Bi="LruGarbageCollector",nl=1048576;function qi([r,e],[t,n]){const s=N(r,t);return s===0?N(e,n):s}class rl{constructor(e){this.ui=e,this.buffer=new G(qi),this.ci=0}li(){return++this.ci}Ei(e){const t=[e,this.li()];if(this.buffer.size<this.ui)this.buffer=this.buffer.add(t);else{const n=this.buffer.last();qi(t,n)<0&&(this.buffer=this.buffer.delete(n).add(t))}}get maxValue(){return this.buffer.last()[0]}}class sl{constructor(e,t,n){this.garbageCollector=e,this.asyncQueue=t,this.localStore=n,this.hi=null}start(){this.garbageCollector.params.cacheSizeCollectionThreshold!==-1&&this.Ti(6e4)}stop(){this.hi&&(this.hi.cancel(),this.hi=null)}get started(){return this.hi!==null}Ti(e){T(Bi,`Garbage collection scheduled in ${e}ms`),this.hi=this.asyncQueue.enqueueAfterDelay("lru_garbage_collection",e,async()=>{this.hi=null;try{await this.localStore.collectGarbage(this.garbageCollector)}catch(t){zt(t)?T(Bi,"Ignoring IndexedDB error during garbage collection: ",t):await $t(t)}await this.Ti(3e5)})}}class il{constructor(e,t){this.Pi=e,this.params=t}calculateTargetCount(e,t){return this.Pi.Ii(e).next(n=>Math.floor(t/100*n))}nthSequenceNumber(e,t){if(t===0)return p.resolve(Rr.Lr);const n=new rl(t);return this.Pi.forEachTarget(e,s=>n.Ei(s.sequenceNumber)).next(()=>this.Pi.Ri(e,s=>n.Ei(s))).next(()=>n.maxValue)}removeTargets(e,t,n){return this.Pi.removeTargets(e,t,n)}removeOrphanedDocuments(e,t){return this.Pi.removeOrphanedDocuments(e,t)}collect(e,t){return this.params.cacheSizeCollectionThreshold===-1?(T("LruGarbageCollector","Garbage collection skipped; disabled"),p.resolve(Fi)):this.getCacheSize(e).next(n=>n<this.params.cacheSizeCollectionThreshold?(T("LruGarbageCollector",`Garbage collection skipped; Cache size ${n} is lower than threshold ${this.params.cacheSizeCollectionThreshold}`),Fi):this.Ai(e,t))}getCacheSize(e){return this.Pi.getCacheSize(e)}Ai(e,t){let n,s,i,a,o,u,c;const l=Date.now();return this.calculateTargetCount(e,this.params.percentileToCollect).next(h=>(h>this.params.maximumSequenceNumbersToCollect?(T("LruGarbageCollector",`Capping sequence numbers to collect down to the maximum of ${this.params.maximumSequenceNumbersToCollect} from ${h}`),s=this.params.maximumSequenceNumbersToCollect):s=h,a=Date.now(),this.nthSequenceNumber(e,s))).next(h=>(n=h,o=Date.now(),this.removeTargets(e,n,t))).next(h=>(i=h,u=Date.now(),this.removeOrphanedDocuments(e,n))).next(h=>(c=Date.now(),At()<=Le.DEBUG&&T("LruGarbageCollector",`LRU Garbage Collection
	Counted targets in ${a-l}ms
	Determined least recently used ${s} in `+(o-a)+`ms
	Removed ${i} targets in `+(u-o)+`ms
	Removed ${h} documents in `+(c-u)+`ms
Total Duration: ${c-l}ms`),p.resolve({didRun:!0,sequenceNumbersCollected:s,targetsRemoved:i,documentsRemoved:h})))}}function al(r,e){return new il(r,e)}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const io="firestore.googleapis.com",$i=!0;class zi{constructor(e){if(e.host===void 0){if(e.ssl!==void 0)throw new w(g.INVALID_ARGUMENT,"Can't provide ssl option if host option is not set");this.host=io,this.ssl=$i}else this.host=e.host,this.ssl=e.ssl??$i;if(this.isUsingEmulator=e.emulatorOptions!==void 0,this.credentials=e.credentials,this.ignoreUndefinedProperties=!!e.ignoreUndefinedProperties,this.localCache=e.localCache,e._customHeaders&&(this._customHeaders={...e._customHeaders}),e.cacheSizeBytes===void 0)this.cacheSizeBytes=so;else{if(e.cacheSizeBytes!==-1&&e.cacheSizeBytes<nl)throw new w(g.INVALID_ARGUMENT,"cacheSizeBytes must be at least 1048576");this.cacheSizeBytes=e.cacheSizeBytes}if(Pu("experimentalForceLongPolling",e.experimentalForceLongPolling,"experimentalAutoDetectLongPolling",e.experimentalAutoDetectLongPolling),this.experimentalForceLongPolling=!!e.experimentalForceLongPolling,this.experimentalForceLongPolling?this.experimentalAutoDetectLongPolling=!1:e.experimentalAutoDetectLongPolling===void 0?this.experimentalAutoDetectLongPolling=!0:this.experimentalAutoDetectLongPolling=!!e.experimentalAutoDetectLongPolling,this.experimentalLongPollingOptions=to(e.experimentalLongPollingOptions??{}),(function(n){if(n.timeoutSeconds!==void 0){if(isNaN(n.timeoutSeconds))throw new w(g.INVALID_ARGUMENT,`invalid long polling timeout: ${n.timeoutSeconds} (must not be NaN)`);if(n.timeoutSeconds<5)throw new w(g.INVALID_ARGUMENT,`invalid long polling timeout: ${n.timeoutSeconds} (minimum allowed value is 5)`);if(n.timeoutSeconds>30)throw new w(g.INVALID_ARGUMENT,`invalid long polling timeout: ${n.timeoutSeconds} (maximum allowed value is 30)`)}})(this.experimentalLongPollingOptions),this.useFetchStreams=!!e.useFetchStreams,e.grpcFlowControlWindow!==void 0){if(typeof e.grpcFlowControlWindow!="number"||e.grpcFlowControlWindow<=0||e.grpcFlowControlWindow>2147483647||!Number.isInteger(e.grpcFlowControlWindow))throw new w(g.INVALID_ARGUMENT,"grpcFlowControlWindow must be a positive integer and cannot exceed 2147483647");this.grpcFlowControlWindow=e.grpcFlowControlWindow}}isEqual(e){return this.host===e.host&&this.ssl===e.ssl&&this.credentials===e.credentials&&this.cacheSizeBytes===e.cacheSizeBytes&&this.experimentalForceLongPolling===e.experimentalForceLongPolling&&this.experimentalAutoDetectLongPolling===e.experimentalAutoDetectLongPolling&&(function(n,s){return n.timeoutSeconds===s.timeoutSeconds})(this.experimentalLongPollingOptions,e.experimentalLongPollingOptions)&&this.ignoreUndefinedProperties===e.ignoreUndefinedProperties&&this.useFetchStreams===e.useFetchStreams&&this.grpcFlowControlWindow===e.grpcFlowControlWindow&&(function(n,s){if(n===s)return!0;if(!n||!s)return!1;const i=Object.keys(n),a=Object.keys(s);if(i.length!==a.length)return!1;for(const o of i)if(n[o]!==s[o])return!1;return!0})(this._customHeaders,e._customHeaders)}}let Cs=class{constructor(e,t,n,s){this._authCredentials=e,this._appCheckCredentials=t,this._databaseId=n,this._app=s,this.type="firestore-lite",this._persistenceKey="(lite)",this._settings=new zi({}),this._settingsFrozen=!1,this._emulatorOptions={},this._terminateTask="notTerminated"}get app(){if(!this._app)throw new w(g.FAILED_PRECONDITION,"Firestore was not initialized using the Firebase SDK. 'app' is not available");return this._app}get _initialized(){return this._settingsFrozen}get _terminated(){return this._terminateTask!=="notTerminated"}_setSettings(e){if(this._settingsFrozen)throw new w(g.FAILED_PRECONDITION,"Firestore has already been started and its settings can no longer be changed. You can only modify settings before calling any other methods on a Firestore object.");this._settings=new zi(e),this._emulatorOptions=e.emulatorOptions||{},e.credentials!==void 0&&(this._authCredentials=(function(n){if(!n)return new Mc;switch(n.type){case"firstParty":return new Fc(n.sessionIndex||"0",n.iamToken||null,n.authTokenFactory||null);case"provider":return n.client;default:throw new w(g.INVALID_ARGUMENT,"makeAuthCredentialsProvider failed due to invalid credential type")}})(e.credentials))}_getSettings(){return this._settings}_getEmulatorOptions(){return this._emulatorOptions}_freezeSettings(){return this._settingsFrozen=!0,this._settings}_delete(){return this._terminateTask==="notTerminated"&&(this._terminateTask=this._terminate()),this._terminateTask}async _restart(){this._terminateTask==="notTerminated"?await this._terminate():this._terminateTask="notTerminated"}toJSON(){return{app:this._app,databaseId:this._databaseId,settings:this._settings}}_terminate(){return(function(t){const n=Ui.get(t);n&&(T(Jc,"Removing Datastore"),Ui.delete(t),n.terminate())})(this),Promise.resolve()}};function ol(r,e,t,n={}){var c;r=gt(r,Cs);const s=aa(e),i=r._getSettings(),a={...i,emulatorOptions:r._getEmulatorOptions()},o=`${e}:${t}`;s&&au(`https://${o}`),i.host!==io&&i.host!==o&&ve("Host has been set in both settings() and connectFirestoreEmulator(), emulator host will be used.");const u={...i,host:o,ssl:s,emulatorOptions:n};if(!ou(u,a)&&(r._setSettings(u),n.mockUserToken)){let l,h;if(typeof n.mockUserToken=="string")l=n.mockUserToken,h=ie.MOCK_USER;else{l=uu(n.mockUserToken,(c=r._app)==null?void 0:c.options.projectId);const d=n.mockUserToken.sub||n.mockUserToken.user_id;if(!d)throw new w(g.INVALID_ARGUMENT,"mockUserToken must contain 'sub' or 'user_id' field!");h=new ie(d)}r._authCredentials=new Lc(new eo(l,h))}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ns{constructor(e,t,n){this.converter=t,this._query=n,this.type="query",this.firestore=e}withConverter(e){return new Ns(this.firestore,e,this._query)}}class j{constructor(e,t,n){this.converter=t,this._key=n,this.type="document",this.firestore=e}get _path(){return this._key.path}get id(){return this._key.path.lastSegment()}get path(){return this._key.path.canonicalString()}get parent(){return new vn(this.firestore,this.converter,this._key.path.popLast())}withConverter(e){return new j(this.firestore,e,this._key)}toJSON(){return{type:j._jsonSchemaVersion,referencePath:this._key.toString()}}static fromJSON(e,t,n){if(Nn(t,j._jsonSchema))return new j(e,n||null,new A(U.fromString(t.referencePath)))}}j._jsonSchemaVersion="firestore/documentReference/1.0",j._jsonSchema={type:z("string",j._jsonSchemaVersion),referencePath:z("string")};class vn extends Ns{constructor(e,t,n){super(e,t,Is(n)),this._path=n,this.type="collection"}get id(){return this._query.path.lastSegment()}get path(){return this._query.path.canonicalString()}get parent(){const e=this._path.popLast();return e.isEmpty()?null:new j(this.firestore,null,new A(e))}withConverter(e){return new vn(this.firestore,e,this._path)}}function Sd(r,e,...t){if(r=mt(r),arguments.length===1&&(e=ds.newId()),Ru("doc","path",e),r instanceof Cs){const n=U.fromString(e,...t);return fi(n),new j(r,null,new A(n))}{if(!(r instanceof j||r instanceof vn))throw new w(g.INVALID_ARGUMENT,"Expected first argument to doc() to be a CollectionReference, a DocumentReference or FirebaseFirestore");const n=r._path.child(U.fromString(e,...t));return fi(n),new j(r.firestore,r instanceof vn?r.converter:null,new A(n))}}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ds{constructor(e,t){this.pattern=e,this.options=t}isEqual(e){return this.pattern===e.pattern&&this.options===e.options}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *//**
 * @license
 * Copyright 2024 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class fe{constructor(e){this._values=(e||[]).map(t=>t)}toArray(){return this._values.map(e=>e)}isEqual(e){return(function(n,s){if(n.length!==s.length)return!1;for(let i=0;i<n.length;++i)if(n[i]!==s[i])return!1;return!0})(this._values,e._values)}toJSON(){return{type:fe._jsonSchemaVersion,vectorValues:this._values}}static fromJSON(e){if(Nn(e,fe._jsonSchema)){if(Array.isArray(e.vectorValues)&&e.vectorValues.every(t=>typeof t=="number"))return new fe(e.vectorValues);throw new w(g.INVALID_ARGUMENT,"Expected 'vectorValues' field to be a number array")}}}fe._jsonSchemaVersion="firestore/vectorValue/1.0",fe._jsonSchema={type:z("string",fe._jsonSchemaVersion),vectorValues:z("object")};/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const ul=/^__.*__$/;class cl{constructor(e,t,n){this.data=e,this.fieldMask=t,this.fieldTransforms=n}toMutation(e,t){return this.fieldMask!==null?new at(e,this.data,this.fieldMask,t,this.fieldTransforms):new kn(e,this.data,t,this.fieldTransforms)}}class ao{constructor(e,t,n){this.data=e,this.fieldMask=t,this.fieldTransforms=n}toMutation(e,t){return new at(e,this.data,this.fieldMask,t,this.fieldTransforms)}}function oo(r){switch(r){case 0:case 2:case 1:return!0;case 3:case 4:return!1;default:throw v(40011,{dataSource:r})}}class ks{constructor(e,t,n,s,i,a){this.settings=e,this.databaseId=t,this.serializer=n,this.ignoreUndefinedProperties=s,i===void 0&&this.validatePath(),this.fieldTransforms=i||[],this.fieldMask=a||[]}get path(){return this.settings.path}get dataSource(){return this.settings.dataSource}contextWith(e){return new ks({...this.settings,...e},this.databaseId,this.serializer,this.ignoreUndefinedProperties,this.fieldTransforms,this.fieldMask)}childContextForField(e){var s;const t=(s=this.path)==null?void 0:s.child(e),n=this.contextWith({path:t,arrayElement:!1});return n.validatePathSegment(e),n}childContextForFieldPath(e){var s;const t=(s=this.path)==null?void 0:s.child(e),n=this.contextWith({path:t,arrayElement:!1});return n.validatePath(),n}childContextForArray(e){return this.contextWith({path:void 0,arrayElement:!0})}createError(e){return hr(e,this.settings.methodName,this.settings.hasConverter||!1,this.path,this.settings.targetDoc)}contains(e){return this.fieldMask.find(t=>e.isPrefixOf(t))!==void 0||this.fieldTransforms.find(t=>e.isPrefixOf(t.field))!==void 0}validatePath(){if(this.path)for(let e=0;e<this.path.length;e++)this.validatePathSegment(this.path.get(e))}validatePathSegment(e){if(e.length===0)throw this.createError("Document fields must not be empty");if(oo(this.dataSource)&&ul.test(e))throw this.createError('Document fields cannot begin and end with "__"')}}class ll{constructor(e,t,n){this.databaseId=e,this.ignoreUndefinedProperties=t,this.serializer=n||Vr(e)}createContext(e,t,n,s=!1){return new ks({dataSource:e,methodName:t,targetDoc:n,path:Ee.emptyPath(),arrayElement:!1,hasConverter:s},this.databaseId,this.serializer,this.ignoreUndefinedProperties)}}function uo(r){const e=r._freezeSettings(),t=Vr(r._databaseId);return new ll(r._databaseId,!!e.ignoreUndefinedProperties,t)}function hl(r,e,t,n,s,i={}){const a=r.createContext(i.merge||i.mergeFields?2:0,e,t,s);Ls("Data must be an object, but it was:",a,n);const o=co(n,a);let u,c;if(i.merge)u=new ge(a.fieldMask),c=a.fieldTransforms;else if(i.mergeFields){const l=[];for(const h of i.mergeFields){const d=Ft(e,h,t);if(!a.contains(d))throw new w(g.INVALID_ARGUMENT,`Field '${d}' is specified in your field mask but missing from your input data.`);mo(l,d)||l.push(d)}u=new ge(l),c=a.fieldTransforms.filter(h=>u.covers(h.field))}else u=null,c=a.fieldTransforms;return new cl(new ue(o),u,c)}class Pr extends Ar{_toFieldTransform(e){if(e.dataSource!==2)throw e.dataSource===1?e.createError(`${this._methodName}() can only appear at the top level of your update data`):e.createError(`${this._methodName}() cannot be used with set() unless you pass {merge:true}`);return e.fieldMask.push(e.path),null}isEqual(e){return e instanceof Pr}}class Ms extends Ar{_toFieldTransform(e){return new Lu(e.path,new yn)}isEqual(e){return e instanceof Ms}}function fl(r,e,t,n){const s=r.createContext(1,e,t);Ls("Data must be an object, but it was:",s,n);const i=[],a=ue.empty();it(n,(u,c)=>{const l=fo(e,u,t);c=mt(c);const h=s.childContextForFieldPath(l);if(c instanceof Pr)i.push(l);else{const d=Et(c,h);d!=null&&(i.push(l),a.set(l,d))}});const o=new ge(i);return new ao(a,o,s.fieldTransforms)}function dl(r,e,t,n,s,i){const a=r.createContext(1,e,t),o=[Ft(e,n,t)],u=[s];if(i.length%2!=0)throw new w(g.INVALID_ARGUMENT,`Function ${e}() needs to be called with an even number of arguments that alternate between field names and values.`);for(let d=0;d<i.length;d+=2)o.push(Ft(e,i[d])),u.push(i[d+1]);const c=[],l=ue.empty();for(let d=o.length-1;d>=0;--d)if(!mo(c,o[d])){const _=o[d];let y=u[d];y=mt(y);const x=a.childContextForFieldPath(_);if(y instanceof Pr)c.push(_);else{const P=Et(y,x);P!=null&&(c.push(_),l.set(_,P))}}const h=new ge(c);return new ao(l,h,a.fieldTransforms)}function Et(r,e,t){if(ho(r=mt(r)))return Ls("Unsupported field value:",e,r),co(r,e);if(r instanceof Ar)return(function(s,i){if(!oo(i.dataSource))throw i.createError(`${s._methodName}() can only be used with update() and set()`);if(!i.path)throw i.createError(`${s._methodName}() is not currently supported inside arrays`);const a=s._toFieldTransform(i);a&&i.fieldTransforms.push(a)})(r,e),null;if(r===void 0&&e.ignoreUndefinedProperties)return null;if(e.path&&e.fieldMask.push(e.path),r instanceof Array){if(e.settings.arrayElement&&e.dataSource!==4)throw e.createError("Nested arrays are not supported");return(function(s,i){const a=[];let o=0;for(const u of s){let c=Et(u,i.childContextForArray(o));c==null&&(c={nullValue:"NULL_VALUE"}),a.push(c),o++}return{arrayValue:{values:a}}})(r,e)}return(function(s,i,a){if((s=mt(s))===null)return{nullValue:"NULL_VALUE"};if(typeof s=="number")return yr(i.serializer,s);if(typeof s=="boolean")return{booleanValue:s};if(typeof s=="string")return{stringValue:s};if(s instanceof Date){const o=L.fromDate(s);return{timestampValue:on(i.serializer,o)}}if(s instanceof L){const o=new L(s.seconds,1e3*Math.floor(s.nanoseconds/1e3));return{timestampValue:on(i.serializer,o)}}if(lo(s)){const o=L.fromInstant(s),u=new L(o.seconds,1e3*Math.floor(o.nanoseconds/1e3));return{timestampValue:on(i.serializer,u)}}if(s instanceof Ne)return{geoPointValue:{latitude:s.latitude,longitude:s.longitude}};if(s instanceof _e)return s.subtype===0?{bytesValue:es(i.serializer,s._byteString)}:(function(u,c){const l=c.toUint8Array(),h=new Uint8Array(l.length+1);return h[0]=c.subtype,h.set(l,1),{mapValue:{fields:{[gr]:{bytesValue:es(u,q.fromUint8Array(h))}}}}})(i.serializer,s);if(s instanceof j){const o=i.databaseId,u=s.firestore._databaseId;if(!u.isEqual(o))throw i.createError(`Document reference is for database ${u.projectId}/${u.database} but should be for database ${o.projectId}/${o.database}`);return{referenceValue:Rs(s.firestore._databaseId||i.databaseId,s._key.path)}}if(s instanceof fe)return(function(u,c){const l=u instanceof fe?u.toArray():u;return{mapValue:{fields:{[gs]:{stringValue:ys},[dn]:{arrayValue:{values:l.map(d=>{if(typeof d!="number")throw c.createError("VectorValues must only contain numeric values.");return Ts(c.serializer,d)})}}}}}})(s,i);if(s instanceof Ds)return(function(u){return{mapValue:{fields:{[Ge]:{mapValue:{fields:{[er]:{stringValue:u.pattern},[tr]:{stringValue:u.options}}}}}}}})(s);if(s instanceof Ps)return(function(u){return{mapValue:{fields:{[mn]:{stringValue:u.value}}}}})(s);if(s instanceof Ss)return(function(u){return{mapValue:{fields:{[Tt]:Ct(u.value)}}}})(s);if(s instanceof xs)return(function(u){return{mapValue:{fields:{[Je]:{stringValue:u.stringValue}}}}})(s);if(s instanceof bs)return(function(u){return{mapValue:{fields:{[ct]:{mapValue:{fields:{[nr]:Ct(u.seconds),[rr]:Ct(u.increment)}}}}}}})(s);if(s instanceof Ue)return(function(){return{mapValue:{fields:{[pa]:{nullValue:"NULL_VALUE"}}}}})();if(s instanceof Oe)return(function(){return{mapValue:{fields:{[Es]:{nullValue:"NULL_VALUE"}}}}})();if(Za(s))return s._toProto(i.serializer);throw i.createError(`Unsupported field value: ${ms(s)}`)})(r,e)}function co(r,e){const t={};return ua(r)?e.path&&e.path.length>0&&e.fieldMask.push(e.path):it(r,(n,s)=>{const i=Et(s,e.childContextForField(n));i!=null&&(t[n]=i)}),{mapValue:{fields:t}}}function lo(r){if(typeof r!="object"||r===null)return!1;if(typeof Temporal<"u"&&typeof Temporal.Instant=="function"&&r instanceof Temporal.Instant)return!0;const e=r;return e[Symbol.toStringTag]==="Temporal.Instant"&&typeof e.i=="bigint"}function ho(r){return!(typeof r!="object"||r===null||r instanceof Array||r instanceof Date||r instanceof L||r instanceof Ne||r instanceof _e||r instanceof j||r instanceof Ar||r instanceof fe||r instanceof Ue||r instanceof Oe||r instanceof Ss||r instanceof xs||r instanceof Ds||r instanceof Ps||r instanceof bs||lo(r)||Za(r))}function Ls(r,e,t){if(!ho(t)||!Cn(t)){const n=ms(t);throw n==="an object"?e.createError(r+" a custom object"):e.createError(r+" "+n)}}function Ft(r,e,t){if((e=mt(e))instanceof vr)return e._internalPath;if(typeof e=="string")return fo(r,e);throw hr("Field path arguments must be of type string or ",r,!1,void 0,t)}const ml=new RegExp("[~\\*/\\[\\]]");function fo(r,e,t){if(e.search(ml)>=0)throw hr(`Invalid field path (${e}). Paths must not contain '~', '*', '/', '[', or ']'`,r,!1,void 0,t);try{return new vr(...e.split("."))._internalPath}catch{throw hr(`Invalid field path (${e}). Paths must not be empty, begin with '.', end with '.', or contain '..'`,r,!1,void 0,t)}}function hr(r,e,t,n,s){const i=n&&!n.isEmpty(),a=s!==void 0;let o=`Function ${e}() called with invalid data`;t&&(o+=" (via `toFirestore()`)"),o+=". ";let u="";return(i||a)&&(u+=" (found",i&&(u+=` in field ${n}`),a&&(u+=` in document ${s}`),u+=")"),new w(g.INVALID_ARGUMENT,o+r+u)}function mo(r,e){return r.some(t=>t.isEqual(e))}function pl(r){return typeof r._readUserData=="function"}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class oe{constructor(e){this.optionDefinitions=e}_getKnownOptions(e,t){const n=ue.empty();for(const s in this.optionDefinitions)if(this.optionDefinitions.hasOwnProperty(s)){const i=this.optionDefinitions[s];if(s in e){const a=e[s];let o;i.nestedOptions&&Cn(a)?o={mapValue:{fields:new oe(i.nestedOptions).getOptionsProto(t,a)}}:a&&(o=Et(a,t)??void 0),o&&n.set(Ee.fromServerFormat(i.serverName),o)}}return n}getOptionsProto(e,t,n){const s=this._getKnownOptions(t,e);if(n){const i=new Map(Au(n,(a,o)=>[Ee.fromServerFormat(o),a!==void 0?Et(a,e):null]));s.setAll(i)}return s.value.mapValue.fields??{}}}/**
 * @license
 * Copyright 2024 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function _l(r){return typeof r=="object"&&r!==null&&!!("nullValue"in r&&(r.nullValue===null||r.nullValue==="NULL_VALUE")||"booleanValue"in r&&(r.booleanValue===null||typeof r.booleanValue=="boolean")||"integerValue"in r&&(r.integerValue===null||typeof r.integerValue=="number"||typeof r.integerValue=="string")||"doubleValue"in r&&(r.doubleValue===null||typeof r.doubleValue=="number")||"timestampValue"in r&&(r.timestampValue===null||(function(t){return typeof t=="object"&&t!==null&&"seconds"in t&&(t.seconds===null||typeof t.seconds=="number"||typeof t.seconds=="string")&&"nanos"in t&&(t.nanos===null||typeof t.nanos=="number")})(r.timestampValue))||"stringValue"in r&&(r.stringValue===null||typeof r.stringValue=="string")||"bytesValue"in r&&(r.bytesValue===null||r.bytesValue instanceof Uint8Array)||"referenceValue"in r&&(r.referenceValue===null||typeof r.referenceValue=="string")||"geoPointValue"in r&&(r.geoPointValue===null||(function(t){return typeof t=="object"&&t!==null&&"latitude"in t&&(t.latitude===null||typeof t.latitude=="number")&&"longitude"in t&&(t.longitude===null||typeof t.longitude=="number")})(r.geoPointValue))||"arrayValue"in r&&(r.arrayValue===null||(function(t){return typeof t=="object"&&t!==null&&!(!("values"in t)||t.values!==null&&!Array.isArray(t.values))})(r.arrayValue))||"mapValue"in r&&(r.mapValue===null||(function(t){return typeof t=="object"&&t!==null&&!(!("fields"in t)||t.fields!==null&&!Cn(t.fields))})(r.mapValue))||"fieldReferenceValue"in r&&(r.fieldReferenceValue===null||typeof r.fieldReferenceValue=="string")||"functionValue"in r&&(r.functionValue===null||(function(t){return typeof t=="object"&&t!==null&&!(!("name"in t)||t.name!==null&&typeof t.name!="string"||!("args"in t)||t.args!==null&&!Array.isArray(t.args))})(r.functionValue))||"pipelineValue"in r&&(r.pipelineValue===null||(function(t){return typeof t=="object"&&t!==null&&!(!("stages"in t)||t.stages!==null&&!Array.isArray(t.stages))})(r.pipelineValue)))}function Cd(){return new Ms("serverTimestamp")}function gl(r){return new fe(r)}/**
 * @license
 * Copyright 2024 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function E(r){let e;return r instanceof ot?r:(e=Cn(r)?Vl(r):r instanceof Array?vl(r):po(r,void 0),e)}function $r(r){if(r instanceof ot)return r;if(r instanceof fe)return An(r);if(Array.isArray(r))return An(gl(r));throw new Error("Unsupported value: "+typeof r)}function br(r){return ma(r)?Tl(r):E(r)}class ot{constructor(){this._protoValueType="ProtoValue"}add(e){return new m("add",[this,E(e)],"add")}asBoolean(){if(this instanceof et)return this;if(this instanceof Kt)return new go(this);if(this instanceof On)return new Il(this);if(this instanceof m)return new _o(this);throw new w("invalid-argument",`Conversion of type ${typeof this} to BooleanExpression not supported.`)}subtract(e){return new m("subtract",[this,E(e)],"subtract")}multiply(e){return new m("multiply",[this,E(e)],"multiply")}divide(e){return new m("divide",[this,E(e)],"divide")}mod(e){return new m("mod",[this,E(e)],"mod")}equal(e){return new m("equal",[this,E(e)],"equal").asBoolean()}notEqual(e){return new m("not_equal",[this,E(e)],"notEqual").asBoolean()}lessThan(e){return new m("less_than",[this,E(e)],"lessThan").asBoolean()}lessThanOrEqual(e){return new m("less_than_or_equal",[this,E(e)],"lessThanOrEqual").asBoolean()}greaterThan(e){return new m("greater_than",[this,E(e)],"greaterThan").asBoolean()}greaterThanOrEqual(e){return new m("greater_than_or_equal",[this,E(e)],"greaterThanOrEqual").asBoolean()}arrayConcat(e,...t){const n=[e,...t].map(s=>E(s));return new m("array_concat",[this,...n],"arrayConcat")}arrayContains(e){return new m("array_contains",[this,E(e)],"arrayContains").asBoolean()}arrayContainsAll(e){const t=Array.isArray(e)?new Zt(e.map(E),"arrayContainsAll"):e;return new m("array_contains_all",[this,t],"arrayContainsAll").asBoolean()}arrayContainsAny(e){const t=Array.isArray(e)?new Zt(e.map(E),"arrayContainsAny"):e;return new m("array_contains_any",[this,t],"arrayContainsAny").asBoolean()}arrayReverse(){return new m("array_reverse",[this])}arrayLength(){return new m("array_length",[this],"arrayLength")}equalAny(e){const t=Array.isArray(e)?new Zt(e.map(E),"equalAny"):e;return new m("equal_any",[this,t],"equalAny").asBoolean()}notEqualAny(e){const t=Array.isArray(e)?new Zt(e.map(E),"notEqualAny"):e;return new m("not_equal_any",[this,t],"notEqualAny").asBoolean()}exists(){return new m("exists",[this],"exists").asBoolean()}charLength(){return new m("char_length",[this],"charLength")}like(e){return new m("like",[this,E(e)],"like").asBoolean()}regexContains(e){return new m("regex_contains",[this,E(e)],"regexContains").asBoolean()}regexFind(e){return new m("regex_find",[this,E(e)],"regexFind")}regexFindAll(e){return new m("regex_find_all",[this,E(e)],"regexFindAll")}regexMatch(e){return new m("regex_match",[this,E(e)],"regexMatch").asBoolean()}stringContains(e){return new m("string_contains",[this,E(e)],"stringContains").asBoolean()}startsWith(e){return new m("starts_with",[this,E(e)],"startsWith").asBoolean()}endsWith(e){return new m("ends_with",[this,E(e)],"endsWith").asBoolean()}toLower(){return new m("to_lower",[this],"toLower")}toUpper(){return new m("to_upper",[this],"toUpper")}trim(e){const t=[this];return e&&t.push(E(e)),new m("trim",t,"trim")}ltrim(e){const t=[this];return e&&t.push(E(e)),new m("ltrim",t,"ltrim")}rtrim(e){const t=[this];return e&&t.push(E(e)),new m("rtrim",t,"rtrim")}type(){return new m("type",[this])}isType(e){return new m("is_type",[this,An(e)],"isType").asBoolean()}stringConcat(e,...t){const n=[e,...t].map(E);return new m("string_concat",[this,...n],"stringConcat")}stringIndexOf(e){return new m("string_index_of",[this,E(e)],"stringIndexOf")}stringRepeat(e){return new m("string_repeat",[this,E(e)],"stringRepeat")}stringReplaceAll(e,t){return new m("string_replace_all",[this,E(e),E(t)],"stringReplaceAll")}stringReplaceOne(e,t){return new m("string_replace_one",[this,E(e),E(t)],"stringReplaceOne")}concat(e,...t){const n=[e,...t].map(E);return new m("concat",[this,...n],"concat")}reverse(){return new m("reverse",[this],"reverse")}arrayFilter(e,t){return new m("array_filter",[this,E(e),t],"arrayFilter")}arrayTransform(e,t){return new m("array_transform",[this,E(e),t],"arrayTransform")}arrayTransformWithIndex(e,t,n){return new m("array_transform",[this,E(e),E(t),n],"arrayTransformWithIndex")}arraySlice(e,t){const n=[this,E(e)];return t!==void 0&&n.push(E(t)),new m("array_slice",n,"arraySlice")}arrayFirst(){return new m("array_first",[this],"arrayFirst")}arrayFirstN(e){return new m("array_first_n",[this,E(e)],"arrayFirstN")}arrayLast(){return new m("array_last",[this],"arrayLast")}arrayLastN(e){return new m("array_last_n",[this,E(e)],"arrayLastN")}arrayMaximum(){return new m("maximum",[this],"arrayMaximum")}arrayMaximumN(e){return new m("maximum_n",[this,E(e)],"arrayMaximumN")}arrayMinimum(){return new m("minimum",[this],"arrayMinimum")}arrayMinimumN(e){return new m("minimum_n",[this,E(e)],"arrayMinimumN")}arrayIndexOf(e){return new m("array_index_of",[this,E(e),E("first")],"arrayIndexOf")}arrayLastIndexOf(e){return new m("array_index_of",[this,E(e),E("last")],"arrayLastIndexOf")}arrayIndexOfAll(e){return new m("array_index_of_all",[this,E(e)],"arrayIndexOfAll")}byteLength(){return new m("byte_length",[this],"byteLength")}ceil(){return new m("ceil",[this])}floor(){return new m("floor",[this])}abs(){return new m("abs",[this])}exp(){return new m("exp",[this])}mapGet(e){return new m("map_get",[this,An(e)],"mapGet")}mapSet(e,t,...n){const s=[this,E(e),E(t),...n.map(E)];return new m("map_set",s,"mapSet")}mapKeys(){return new m("map_keys",[this],"mapKeys")}mapValues(){return new m("map_values",[this],"mapValues")}mapEntries(){return new m("map_entries",[this],"mapEntries")}getField(e){return new m("get_field",[this,E(e)],"get_field")}count(){return pe._create("count",[this],"count")}sum(){return pe._create("sum",[this],"sum")}average(){return pe._create("average",[this],"average")}minimum(){return pe._create("minimum",[this],"minimum")}maximum(){return pe._create("maximum",[this],"maximum")}first(){return pe._create("first",[this],"first")}last(){return pe._create("last",[this],"last")}arrayAgg(){return pe._create("array_agg",[this],"arrayAgg")}arrayAggDistinct(){return pe._create("array_agg_distinct",[this],"arrayAggDistinct")}countDistinct(){return pe._create("count_distinct",[this],"countDistinct")}logicalMaximum(e,...t){const n=[e,...t];return new m("maximum",[this,...n.map(E)],"logicalMaximum")}logicalMinimum(e,...t){const n=[e,...t];return new m("minimum",[this,...n.map(E)],"minimum")}vectorLength(){return new m("vector_length",[this],"vectorLength")}cosineDistance(e){return new m("cosine_distance",[this,$r(e)],"cosineDistance")}dotProduct(e){return new m("dot_product",[this,$r(e)],"dotProduct")}euclideanDistance(e){return new m("euclidean_distance",[this,$r(e)],"euclideanDistance")}unixMicrosToTimestamp(){return new m("unix_micros_to_timestamp",[this],"unixMicrosToTimestamp")}timestampToUnixMicros(){return new m("timestamp_to_unix_micros",[this],"timestampToUnixMicros")}unixMillisToTimestamp(){return new m("unix_millis_to_timestamp",[this],"unixMillisToTimestamp")}timestampToUnixMillis(){return new m("timestamp_to_unix_millis",[this],"timestampToUnixMillis")}unixSecondsToTimestamp(){return new m("unix_seconds_to_timestamp",[this],"unixSecondsToTimestamp")}timestampToUnixSeconds(){return new m("timestamp_to_unix_seconds",[this],"timestampToUnixSeconds")}timestampAdd(e,t){return new m("timestamp_add",[this,E(e),E(t)],"timestampAdd")}timestampSubtract(e,t){return new m("timestamp_subtract",[this,E(e),E(t)],"timestampSubtract")}timestampDiff(e,t){return new m("timestamp_diff",[this,br(e),E(t)],"timestampDiff")}timestampExtract(e,t){const n=[this,E(e)];return t&&n.push(E(t)),new m("timestamp_extract",n,"timestampExtract")}documentId(){return new m("document_id",[this],"documentId")}parent(){return new m("parent",[this],"parent")}substring(e,t){const n=E(e);return new m("substring",t===void 0?[this,n]:[this,n,E(t)],"substring")}arrayGet(e){return new m("array_get",[this,E(e)],"arrayGet")}isError(){return new m("is_error",[this],"isError").asBoolean()}ifError(e){const t=new m("if_error",[this,E(e)],"ifError");return e instanceof et?t.asBoolean():t}isAbsent(){return new m("is_absent",[this],"isAbsent").asBoolean()}mapRemove(e){return new m("map_remove",[this,E(e)],"mapRemove")}mapMerge(e,...t){const n=E(e),s=t.map(E);return new m("map_merge",[this,n,...s],"mapMerge")}pow(e){return new m("pow",[this,E(e)])}trunc(e){return e===void 0?new m("trunc",[this]):new m("trunc",[this,E(e)],"trunc")}round(e){return e===void 0?new m("round",[this]):new m("round",[this,E(e)],"round")}collectionId(){return new m("collection_id",[this])}length(){return new m("length",[this])}ln(){return new m("ln",[this])}sqrt(){return new m("sqrt",[this])}stringReverse(){return new m("string_reverse",[this])}ifAbsent(e){return new m("if_absent",[this,E(e)],"ifAbsent")}ifNull(e){return new m("if_null",[this,E(e)],"ifNull")}coalesce(e,...t){return new m("coalesce",[this,E(e),...t.map(E)],"coalesce")}join(e){return new m("join",[this,E(e)],"join")}log10(){return new m("log10",[this])}arraySum(){return new m("sum",[this])}split(e){return new m("split",[this,E(e)])}timestampTruncate(e,t){const n=[this,E(e)];return t&&n.push(E(t)),new m("timestamp_trunc",n)}ascending(){return Al(this)}descending(){return Rl(this)}as(e){return new El(this,e,"as")}}class pe{constructor(e,t){this.name=e,this.params=t,this.exprType="AggregateFunction",this._protoValueType="ProtoValue"}static _create(e,t,n){const s=new pe(e,t);return s._methodName=n,s}as(e){return new yl(this,e,"as")}over(e){return new bl(this.name,this.params,new Pl(e),"over")}_toProto(e){return{functionValue:{name:this.name,args:this.params.map(t=>t._toProto(e))}}}_readUserData(e){e=this._methodName?e.contextWith({methodName:this._methodName}):e,this.params.forEach(t=>t._readUserData(e))}}class yl{constructor(e,t,n){this.aggregate=e,this.alias=t,this._methodName=n}_readUserData(e){this.aggregate._readUserData(e)}}class El{constructor(e,t,n){this.expr=e,this.alias=t,this._methodName=n,this.exprType="AliasedExpression",this.selectable=!0}_readUserData(e){this.expr._readUserData(e)}}class Zt extends ot{constructor(e,t){super(),this.fi=e,this._methodName=t,this.expressionType="ListOfExpressions"}_toProto(e){return{arrayValue:{values:this.fi.map(t=>t._toProto(e))}}}_readUserData(e){this.fi.forEach(t=>t._readUserData(e))}}class On extends ot{constructor(e,t){super(),this.fieldPath=e,this._methodName=t,this.expressionType="Field",this.selectable=!0}get _fieldPath(){return this.fieldPath}get fieldName(){return this.fieldPath.canonicalString()}get alias(){return this.fieldName}get expr(){return this}geoDistance(e){return new m("geo_distance",[this,E(e)],"geoDistance")}_toProto(e){return{fieldReferenceValue:this.fieldPath.canonicalString()}}_readUserData(e){}}function Tl(r){return wl(r,"field")}function wl(r,e){return new On(typeof r=="string"?kt===r?kc()._internalPath:Ft("field",r):r._internalPath,e)}class Kt extends ot{constructor(e,t){super(),this.value=e,this._methodName=t,this.expressionType="Constant"}static _fromProto(e){const t=new Kt(e,void 0);return t._protoValue=e,t}_toProto(e){return I(this._protoValue!==void 0,237),this._protoValue}_getValue(){return this._protoValue}_readUserData(e){e=this._methodName?e.contextWith({methodName:this._methodName}):e,_l(this._protoValue)||(this._protoValue=Et(this.value,e))}}function An(r,e){return po(r,"constant")}function po(r,e){const t=new Kt(r,e);return typeof r=="boolean"?new go(t):t}class m extends ot{constructor(e,t,n,s){super(),this.name=e,this.params=t,this.expressionType="Function",this._optionsProto=void 0,n!==void 0&&(this._methodName=n),s!==void 0&&(this._options=s)}get _optionsUtil(){return new oe({})}_toProto(e){const t={functionValue:{name:this.name,args:this.params.map(n=>n._toProto(e))}};return this._optionsProto&&(t.functionValue.options=this._optionsProto),t}_readUserData(e){e=this._methodName?e.contextWith({methodName:this._methodName}):e,this.params.forEach(t=>t._readUserData(e)),this._options&&(this._optionsProto=this._optionsUtil.getOptionsProto(e,this._options))}}class et extends ot{get _methodName(){return this._expr._methodName}countIf(){return pe._create("count_if",[this],"countIf")}not(){return new m("not",[this],"not").asBoolean()}conditional(e,t){return new m("conditional",[this,e,t],"conditional")}ifError(e){const t=E(e),n=new m("if_error",[this,t],"ifError");return t instanceof et?n.asBoolean():n}_toProto(e){return this._expr._toProto(e)}_readUserData(e){this._expr._readUserData(e)}}class _o extends et{constructor(e){super(),this._expr=e,this.expressionType="Function"}}class go extends et{constructor(e){super(),this._expr=e,this.expressionType="Constant"}_getValue(){return this._expr._getValue()}}class Il extends et{constructor(e){super(),this._expr=e,this.expressionType="Field"}}function Vl(r,e){const t=[];for(const n in r)if(Object.prototype.hasOwnProperty.call(r,n)){const s=r[n];t.push(An(n)),t.push(E(s))}return new m("map",t,"map")}function vl(r){return(function(t,n){return new m("array",t.map(s=>E(s)),n)})(r,"array")}function Al(r){return new yo(br(r),"ascending","ascending")}function Rl(r){return new yo(br(r),"descending","descending")}class yo{constructor(e,t,n){this.expr=e,this.direction=t,this._methodName=n,this._protoValueType="ProtoValue"}_toProto(e){return{mapValue:{fields:{direction:lr(this.direction),expression:this.expr._toProto(e)}}}}_readUserData(e){this.expr._readUserData(e)}}function zr(r){return r instanceof ot}class Pl{constructor(e){this._protoValueType="ProtoValue";const t=e.sort;this.partition=(e.partition??[]).map(br),this.sort=t===void 0?[]:Array.isArray(t)?t:[t],this.documents=e.documents,this.range=e.range}_toProto(e){const t={};return this.partition.length>0&&(t.partition={arrayValue:{values:this.partition.map(n=>n._toProto(e))}}),this.sort.length>0&&(t.sort={arrayValue:{values:this.sort.map(n=>n._toProto(e))}}),this.documents!==void 0&&(t.documents=this.frameToProto(e,this.documents)),this.range!==void 0&&(t.range=this.frameToProto(e,this.range)),{mapValue:{fields:t}}}_readUserData(e){this.partition.forEach(t=>t._readUserData(e)),this.sort.forEach(t=>t._readUserData(e));for(const t of[this.documents,this.range])t!==void 0&&(zr(t.preceding)&&t.preceding._readUserData(e),zr(t.following)&&t.following._readUserData(e))}frameToProto(e,t){const n={};t.preceding!==void 0&&(n.preceding=this.frameBoundToProto(e,t.preceding,"preceding")),t.following!==void 0&&(n.following=this.frameBoundToProto(e,t.following,"following"));const s=t.unit;return s!==void 0&&(n.unit=lr(s)),{mapValue:{fields:n}}}frameBoundToProto(e,t,n){if(typeof t=="number")return yr(e,t);if(ma(t))return lr(t);if(zr(t))return t._toProto(e);throw new w("invalid-argument",`Invalid window frame bound: '${n}'. Expected a number, 'current', 'unbounded', or an Expression.`)}}class bl{constructor(e,t=[],n,s){this.name=e,this.params=t,this.window=n,this._methodName=s,this.exprType="WindowFunction",this._protoValueType="ProtoValue"}as(e){return new xl(this,e,"as")}_toProto(e){const t={functionValue:{name:this.name,args:this.params.map(n=>n._toProto(e))}};return this.window===void 0?t:{functionValue:{name:"over",args:[t,this.window._toProto(e)]}}}_readUserData(e){var t;e=this._methodName?e.contextWith({methodName:this._methodName}):e,this.params.forEach(n=>n._readUserData(e)),(t=this.window)==null||t._readUserData(e)}}class xl{constructor(e,t,n){this.windowFunction=e,this.alias=t,this._methodName=n}_readUserData(e){this.windowFunction._readUserData(e)}}class Te{constructor(e){this.optionsProto=void 0,{rawOptions:this.rawOptions,...this.knownOptions}=e}_readUserData(e){this.optionsProto=this._optionsUtil.getOptionsProto(e,this.knownOptions,this.rawOptions)}_toProto(e){return{name:this._name,options:this.optionsProto}}}class Eo extends Te{get _name(){return"add_fields"}get _optionsUtil(){return new oe({})}constructor(e,t){super(t),this.fields=e}_toProto(e){return{...super._toProto(e),args:[Vn(e,this.fields)]}}_readUserData(e){super._readUserData(e),tt(this.fields,e)}}class To extends Te{get _name(){return"aggregate"}get _optionsUtil(){return new oe({})}constructor(e,t,n){super(n),this.groups=e,this.accumulators=t}_toProto(e){return{...super._toProto(e),args:[Vn(e,this.accumulators),Vn(e,this.groups)]}}_readUserData(e){super._readUserData(e),tt(this.groups,e),tt(this.accumulators,e)}}class wo extends Te{get _name(){return"distinct"}get _optionsUtil(){return new oe({})}constructor(e,t){super(t),this.groups=e}_toProto(e){return{...super._toProto(e),args:[Vn(e,this.groups)]}}_readUserData(e){super._readUserData(e),tt(this.groups,e)}}class xr extends Te{get _name(){return"collection"}get _optionsUtil(){return new oe({forceIndex:{serverName:"force_index"}})}constructor(e,t){super(t),this.gi=Cl(e)}_toProto(e){return{...super._toProto(e),args:[{referenceValue:this.gi}]}}_readUserData(e){super._readUserData(e)}}class Sr extends Te{get _name(){return"collection_group"}get _optionsUtil(){return new oe({forceIndex:{serverName:"force_index"}})}constructor(e,t){super(t),this.collectionId=e}_toProto(e){return{...super._toProto(e),args:[{referenceValue:""},{stringValue:this.collectionId}]}}_readUserData(e){super._readUserData(e)}}class Os extends Te{get _name(){return"database"}get _optionsUtil(){return new oe({})}_toProto(e){return{...super._toProto(e)}}_readUserData(e){super._readUserData(e)}}class Us extends Te{get _name(){return"documents"}get _optionsUtil(){return new oe({})}constructor(e,t){if(super(t),!e||e.length===0)throw new w(g.INVALID_ARGUMENT,"Empty document paths are not allowed in DocumentsSource");const n=e.map(i=>i.startsWith("/")?i:"/"+i),s=new Set(n);if(s.size!==n.length)throw new w(g.INVALID_ARGUMENT,"Duplicate document paths are not allowed in DocumentsSource");this.yi=n,this.wi=s}_toProto(e){return{...super._toProto(e),args:this.yi.map(t=>({referenceValue:t}))}}_readUserData(e){super._readUserData(e)}}class Fs extends Te{get _name(){return"where"}get _optionsUtil(){return new oe({})}constructor(e,t){super(t),this.condition=e}_toProto(e){return{...super._toProto(e),args:[this.condition._toProto(e)]}}_readUserData(e){super._readUserData(e),tt(this.condition,e)}}class Rn extends Te{get _name(){return"limit"}get _optionsUtil(){return new oe({})}constructor(e,t){I(!isNaN(e)&&e!==1/0&&e!==-1/0,34860),super(t),this.limit=e}_toProto(e){return{...super._toProto(e),args:[yr(e,this.limit)]}}}class Ki extends Te{get _name(){return"offset"}get _optionsUtil(){return new oe({})}constructor(e,t){super(t),this.offset=e}_toProto(e){return{...super._toProto(e),args:[yr(e,this.offset)]}}}class Sl extends Te{get _name(){return"select"}get _optionsUtil(){return new oe({})}constructor(e,t){super(t),this.selections=e}_toProto(e){return{...super._toProto(e),args:[Vn(e,this.selections)]}}_readUserData(e){super._readUserData(e),tt(this.selections,e)}}class Bs extends Te{get _name(){return"sort"}get _optionsUtil(){return new oe({})}constructor(e,t){super(t),this.orderings=e}_toProto(e){return{...super._toProto(e),args:this.orderings.map(t=>t._toProto(e))}}_readUserData(e){super._readUserData(e),tt(this.orderings,e)}}class qs extends Te{get _name(){return"replace_with"}get _optionsUtil(){return new oe({})}constructor(e,t){super(t),this.map=e}_toProto(e){return{...super._toProto(e),args:[this.map._toProto(e),lr(qs.Si)]}}_readUserData(e){super._readUserData(e),tt(this.map,e)}}qs.Si="full_replace";function Cl(r){const e=typeof r=="string"?r:r.path;return e.startsWith("/")?e:"/"+e}function tt(r,e){return pl(r)?r._readUserData(e):Array.isArray(r)?r.forEach(t=>t._readUserData(e)):r instanceof Map?r.forEach(t=>t._readUserData(e)):Object.values(r).forEach(t=>t._readUserData(e)),r}// Copyright 2024 Google LLC* @license
class le{constructor(e,t,n){this.serializer=e,this.stages=t,this.listenOptions=n,this.isCorePipeline=!0}getPipelineCollection(){return Cr(this)}getPipelineCollectionGroup(){return $s(this)}getPipelineCollectionId(){return Nl(this)}getPipelineDocuments(){return ss(this)}getPipelineFlavor(){return(function(t){let n="exact";return t.stages.forEach((s,i)=>{s._name!==wo.name&&s._name!==To.name||(n="keyless"),s._name===Sl.name&&n==="exact"&&(n="augmented"),s._name===Eo.name&&i<t.stages.length-1&&n==="exact"&&(n="augmented")}),n})(this)}getPipelineSourceType(){return Qe(this)}}function Qe(r){const e=r.stages[0];return e instanceof xr||e instanceof Sr||e instanceof Os||e instanceof Us?e._name:"unknown"}function Cr(r){if(Qe(r)==="collection")return r.stages[0].gi}function $s(r){if(Qe(r)==="collection_group")return r.stages[0].collectionId}function Nl(r){switch(Qe(r)){case"collection":return U.fromString(Cr(r)).lastSegment();case"collection_group":return $s(r);default:return}}function ss(r){if(Qe(r)==="documents")return r.stages[0].yi}class f{constructor(e,t){this.type=e,this.value=t}static Mi(){return new f("ERROR",void 0)}static Ni(){return new f("UNSET",void 0)}static Bi(){return new f("NULL",Lt)}static newValue(e){return ye(e)?new f("NULL",Lt):(function(n){return!!n&&"booleanValue"in n})(e)?new f("BOOLEAN",e):Pe(e)?new f("INT",e):be(e)?new f("DOUBLE",e):(function(n){return!!n&&"timestampValue"in n&&!!n.timestampValue})(e)?new f("TIMESTAMP",e):(function(n){return!!n&&"stringValue"in n})(e)?new f("STRING",e):(function(n){return!!n&&"bytesValue"in n})(e)?new f("BYTES",e):e.referenceValue?new f("REFERENCE",e):e.geoPointValue?new f("GEO_POINT",e):Ut(e)?new f("ARRAY",e):Hr(e)?new f("VECTOR",e):ht(e)?new f("MAP",e):new f("ERROR",void 0)}Li(){return this.type==="ERROR"||this.type==="UNSET"}$i(){return this.type==="NULL"}}function un(r){if(!r.Li())return r.value}function Io(r){return r instanceof et?r._expr:r}function b(r){if((r=Io(r))instanceof On)return new Dl(r);if(r instanceof Kt)return new kl(r);if(r instanceof Zt)return new Ml(r);if(r instanceof m){if(r.name==="add")return new Ul(r);if(r.name==="subtract")return new Fl(r);if(r.name==="multiply")return new Bl(r);if(r.name==="divide")return new ql(r);if(r.name==="mod")return new $l(r);if(r.name==="and")return new zl(r);if(r.name==="equal")return new th(r);if(r.name==="not_equal")return new nh(r);if(r.name==="less_than")return new rh(r);if(r.name==="less_than_or_equal")return new sh(r);if(r.name==="greater_than")return new ih(r);if(r.name==="greater_than_or_equal")return new ah(r);if(r.name==="array_concat")return new oh(r);if(r.name==="array_reverse")return new uh(r);if(r.name==="array_contains")return new ch(r);if(r.name==="array_contains_all")return new lh(r);if(r.name==="array_contains_any")return new hh(r);if(r.name==="array_length")return new fh(r);if(r.name==="array_element")return new dh(r);if(r.name==="equal_any")return new Vo(r);if(r.name==="not_equal_any")return new jl(r);if(r.name==="is_nan")return new Gl(r);if(r.name==="is_not_nan")return new Wl(r);if(r.name==="is_null")return new Ql(r);if(r.name==="is_not_null")return new Hl(r);if(r.name==="is_error")return new Yl(r);if(r.name==="exists")return new Jl(r);if(r.name==="not")return new Nr(r);if(r.name==="or")return new Kl(r);if(r.name==="xor")return new zs(r);if(r.name==="conditional")return new Xl(r);if(r.name==="maximum")return new Zl(r);if(r.name==="minimum")return new eh(r);if(r.name==="reverse")return new mh(r);if(r.name==="replace_first")return new ph(r);if(r.name==="replace_all")return new _h(r);if(r.name==="char_length")return new gh(r);if(r.name==="byte_length")return new yh(r);if(r.name==="like")return new Eh(r);if(r.name==="regex_contains")return new Th(r);if(r.name==="regex_match")return new wh(r);if(r.name==="string_contains")return new Ih(r);if(r.name==="starts_with")return new Vh(r);if(r.name==="ends_with")return new vh(r);if(r.name==="to_lower")return new Ah(r);if(r.name==="to_upper")return new Rh(r);if(r.name==="trim")return new Ph(r);if(r.name==="string_concat")return new bh(r);if(r.name==="map_get")return new xh(r);if(r.name==="cosine_distance")return new Sh(r);if(r.name==="dot_product")return new Ch(r);if(r.name==="euclidean_distance")return new Nh(r);if(r.name==="vector_length")return new Dh(r);if(r.name==="unix_micros_to_timestamp")return new Uh(r);if(r.name==="timestamp_to_unix_micros")return new qh(r);if(r.name==="unix_millis_to_timestamp")return new Fh(r);if(r.name==="timestamp_to_unix_millis")return new $h(r);if(r.name==="unix_seconds_to_timestamp")return new Bh(r);if(r.name==="timestamp_to_unix_seconds")return new zh(r);if(r.name==="timestamp_add")return new Kh(r);if(r.name==="timestamp_subtract")return new jh(r)}throw new Error(`Unknown Expr : ${r}`)}class Dl{constructor(e){this.expr=e}evaluate(e,t){if(this.expr.fieldName===kt)return f.newValue({referenceValue:cr(e.serializer,t.key)});if(this.expr.fieldName==="__update_time__")return f.newValue({timestampValue:Jn(e.serializer,t.version)});if(this.expr.fieldName==="__create_time__")return f.newValue({timestampValue:Jn(e.serializer,t.createTime)});const n=t.data.field(this.expr._fieldPath);return n?ps(n)?f.newValue((function(i,a){if(i.serverTimestampBehavior==="estimate")return{timestampValue:Jn(i.serializer,S.fromTimestamp(Mt(a)))};if(i.serverTimestampBehavior==="previous"){const o=Dn(a);if(o)return o}return{nullValue:"NULL_VALUE"}})(e,n)):f.newValue(n):f.Ni()}}class kl{constructor(e){this.expr=e}evaluate(e,t){return f.newValue(this.expr._getValue())}}class Ml{constructor(e){this.expr=e}evaluate(e,t){const n=this.expr.fi.map(s=>b(s).evaluate(e,t));return n.some(s=>s.Li())?f.Mi():f.newValue({arrayValue:{values:n.map(s=>s.value)}})}}function ne(r){return be(r)?Number(r.doubleValue):Number(r.integerValue)}function ke(r){return BigInt(r.integerValue)}const Ll=BigInt("0x7fffffffffffffff"),Ol=-BigInt("0x8000000000000000");class Un{constructor(e){this.expr=e}evaluate(e,t){I(this.expr.params.length>=2,24778);const n=b(this.expr.params[0]).evaluate(e,t),s=b(this.expr.params[1]).evaluate(e,t);let i=this.Ui(n,s);for(const a of this.expr.params.slice(2)){const o=b(a).evaluate(e,t);i=this.Ui(i,o)}return i}Ui(e,t){if(e.Li()||t.Li())return f.Mi();if(e.$i()||t.$i())return f.Bi();const n=e.value,s=t.value;if(!be(n)&&!Pe(n)||!be(s)&&!Pe(s))return f.Mi();if(be(n)||be(s)){const i=this.ki(n,s);return i?f.newValue(i):f.Mi()}if(Pe(n)&&Pe(s)){const i=this.Qi(n,s);return i===void 0?f.Mi():typeof i=="number"?f.newValue({doubleValue:i}):i<Ol||i>Ll?f.Mi():f.newValue({integerValue:`${i}`})}return f.Mi()}}function ze(r,e){return W(r)!==W(e)?"TYPE_MISMATCH":Z(r)||Z(e)?"NOT_EQ":ye(r)&&ye(e)?"EQ":ye(r)||ye(e)?"NULL":Ut(r)&&Ut(e)?(function(n,s){var a,o,u;if(((a=n.values)==null?void 0:a.length)!==((o=s.values)==null?void 0:o.length))return"NOT_EQ";let i=!1;for(let c=0;c<(((u=n.values)==null?void 0:u.length)??0);c++){const l=n.values[c],h=s.values[c];switch(ze(l,h)){case"EQ":break;case"NOT_EQ":case"TYPE_MISMATCH":return"NOT_EQ";case"NULL":i=!0;break;default:v(44609,{qi:l,Ki:h})}}return i?"NULL":"EQ"})(r.arrayValue,e.arrayValue):Hr(r)&&Hr(e)||ht(r)&&ht(e)?(function(n,s){const i=n.fields||{},a=s.fields||{};if(_t(i)!==_t(a))return"NOT_EQ";let o=!1;for(const u in i)if(i.hasOwnProperty(u)){if(a[u]===void 0)return"NOT_EQ";switch(ze(i[u],a[u])){case"NOT_EQ":case"TYPE_MISMATCH":return"NOT_EQ";case"NULL":o=!0}}return o?"NULL":"EQ"})(r.mapValue,e.mapValue):(function(n,s){return Ie(n,s,{xe:!1,be:!0,Se:!0})})(r,e)?"EQ":"NOT_EQ"}class Ul extends Un{Qi(e,t){return ke(e)+ke(t)}ki(e,t){return{doubleValue:ne(e)+ne(t)}}}class Fl extends Un{constructor(e){super(e),this.expr=e}Qi(e,t){return ke(e)-ke(t)}ki(e,t){return{doubleValue:ne(e)-ne(t)}}}class Bl extends Un{constructor(e){super(e),this.expr=e}Qi(e,t){return ke(e)*ke(t)}ki(e,t){return{doubleValue:ne(e)*ne(t)}}}class ql extends Un{constructor(e){super(e),this.expr=e}Qi(e,t){const n=ke(t);if(n!==BigInt(0))return ke(e)/n}ki(e,t){const n=ne(t);return n===0?{doubleValue:fn(n)?Number.NEGATIVE_INFINITY:Number.POSITIVE_INFINITY}:{doubleValue:ne(e)/n}}}class $l extends Un{constructor(e){super(e),this.expr=e}Qi(e,t){const n=ke(t);if(n!==BigInt(0))return ke(e)%n}ki(e,t){const n=ne(t);if(n!==0)return{doubleValue:ne(e)%n}}}class zl{constructor(e){this.expr=e}evaluate(e,t){var i;let n=!1,s=!1;for(const a of this.expr.params){const o=b(a).evaluate(e,t);switch(o.type){case"BOOLEAN":if(!((i=o.value)!=null&&i.booleanValue))return f.newValue(X);break;case"NULL":s=!0;break;default:n=!0}}return n?f.Mi():s?f.Bi():f.newValue(de)}}class Nr{constructor(e){this.expr=e}evaluate(e,t){var s;I(this.expr.params.length===1,9634);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"BOOLEAN":return f.newValue({booleanValue:!((s=n.value)!=null&&s.booleanValue)});case"NULL":return f.Bi();default:return f.Mi()}}}class Kl{constructor(e){this.expr=e}evaluate(e,t){var i;let n=!1,s=!1;for(const a of this.expr.params){const o=b(a).evaluate(e,t);switch(o.type){case"BOOLEAN":if((i=o.value)!=null&&i.booleanValue)return f.newValue(de);break;case"NULL":s=!0;break;default:n=!0}}return n?f.Mi():s?f.Bi():f.newValue(X)}}class zs{constructor(e){this.expr=e}evaluate(e,t){var i;let n=!1,s=!1;for(const a of this.expr.params){const o=b(a).evaluate(e,t);switch(o.type){case"BOOLEAN":n=zs.xor(n,!!((i=o.value)!=null&&i.booleanValue));break;case"NULL":s=!0;break;default:return f.Mi()}}return s?f.Bi():f.newValue({booleanValue:n})}static xor(e,t){return(e||t)&&!(e&&t)}}class Vo{constructor(e){this.expr=e}evaluate(e,t){var a,o;I(this.expr.params.length===2,55094);let n=!1;const s=b(this.expr.params[0]).evaluate(e,t);switch(s.type){case"NULL":n=!0;break;case"ERROR":case"UNSET":return f.Mi()}const i=b(this.expr.params[1]).evaluate(e,t);switch(i.type){case"ARRAY":break;case"NULL":n=!0;break;default:return f.Mi()}if(n)return f.Bi();for(const u of((o=(a=i.value)==null?void 0:a.arrayValue)==null?void 0:o.values)??[])switch(ye(s.value)&&ye(u)?"EQ":ze(s.value,u)){case"EQ":return f.newValue(de);case"NOT_EQ":case"TYPE_MISMATCH":break;case"NULL":n=!0;break;default:v(44608,{value:s.value,candidate:u})}return n?f.Bi():f.newValue(X)}}class jl{constructor(e){this.expr=e}evaluate(e,t){return new Nr(new m("not",[new m("equal_any",this.expr.params)])).evaluate(e,t)}}class Gl{constructor(e){this.expr=e}evaluate(e,t){I(this.expr.params.length===1,23322);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"INT":return f.newValue(X);case"DOUBLE":return f.newValue({booleanValue:isNaN(ne(n.value))});case"NULL":return f.Bi();default:return f.Mi()}}}class Wl{constructor(e){this.expr=e}evaluate(e,t){return I(this.expr.params.length===1,50406),new Nr(new m("not",[new m("is_nan",this.expr.params)])).evaluate(e,t)}}class Ql{constructor(e){this.expr=e}evaluate(e,t){switch(I(this.expr.params.length===1,23123),b(this.expr.params[0]).evaluate(e,t).type){case"NULL":return f.newValue(de);case"UNSET":case"ERROR":return f.Mi();default:return f.newValue(X)}}}class Hl{constructor(e){this.expr=e}evaluate(e,t){return I(this.expr.params.length===1,23167),new Nr(new m("not",[new m("is_null",this.expr.params)])).evaluate(e,t)}}class Yl{constructor(e){this.expr=e}evaluate(e,t){return I(this.expr.params.length===1,5228),b(this.expr.params[0]).evaluate(e,t).type==="ERROR"?f.newValue(de):f.newValue(X)}}class Jl{constructor(e){this.expr=e}evaluate(e,t){switch(I(this.expr.params.length===1,6877),b(this.expr.params[0]).evaluate(e,t).type){case"ERROR":return f.Mi();case"UNSET":return f.newValue(X);default:return f.newValue(de)}}}class Xl{constructor(e){this.expr=e}evaluate(e,t){var s;I(this.expr.params.length===3,11706);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"BOOLEAN":return(s=n.value)!=null&&s.booleanValue?b(this.expr.params[1]).evaluate(e,t):b(this.expr.params[2]).evaluate(e,t);case"NULL":return b(this.expr.params[2]).evaluate(e,t);default:return f.Mi()}}}class Zl{constructor(e){this.expr=e}evaluate(e,t){const n=this.expr.params.map(i=>b(i).evaluate(e,t));let s;for(const i of n)switch(i.type){case"ERROR":case"UNSET":case"NULL":continue;default:s=s===void 0||me(i.value,s.value)>0?i:s}return s===void 0?f.Bi():s}}class eh{constructor(e){this.expr=e}evaluate(e,t){const n=this.expr.params.map(i=>b(i).evaluate(e,t));let s;for(const i of n)switch(i.type){case"ERROR":case"UNSET":case"NULL":continue;default:s=s===void 0||me(i.value,s.value)<0?i:s}return s===void 0?f.Bi():s}}class jt{constructor(e){this.expr=e}evaluate(e,t){I(this.expr.params.length===2,31033,`${this.expr.name}() function should have exactly 2 params`);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"ERROR":case"UNSET":return f.Mi()}const s=b(this.expr.params[1]).evaluate(e,t);switch(s.type){case"ERROR":case"UNSET":return f.Mi()}return this.Wi(n,s)}}class th extends jt{constructor(e){super(e),this.expr=e}Wi(e,t){if(e.$i()&&t.$i())return f.newValue(de);if(e.$i()||t.$i()||Z(e.value)||Z(t.value)||W(e.value)!==W(t.value))return f.newValue(X);switch(ze(e.value,t.value)){case"EQ":return f.newValue(de);case"NOT_EQ":return f.newValue(X);case"NULL":return f.Bi();default:v(44615,{left:e,right:t})}}}class nh extends jt{constructor(e){super(e),this.expr=e}Wi(e,t){switch(ze(e.value,t.value)){case"EQ":return f.newValue(X);case"NOT_EQ":case"TYPE_MISMATCH":return f.newValue(de);case"NULL":return f.Bi();default:v(44614,{left:e,right:t})}}}class rh extends jt{constructor(e){super(e),this.expr=e}Wi(e,t){return W(e.value)!==W(t.value)||Z(e.value)||Z(t.value)?f.newValue(X):f.newValue({booleanValue:me(e.value,t.value)<0})}}class sh extends jt{constructor(e){super(e),this.expr=e}Wi(e,t){return W(e.value)!==W(t.value)||Z(e.value)||Z(t.value)?f.newValue(X):ze(e.value,t.value)==="EQ"?f.newValue(de):f.newValue({booleanValue:me(e.value,t.value)<0})}}class ih extends jt{constructor(e){super(e),this.expr=e}Wi(e,t){return W(e.value)!==W(t.value)||Z(e.value)||Z(t.value)?f.newValue(X):f.newValue({booleanValue:me(e.value,t.value)>0})}}class ah extends jt{constructor(e){super(e),this.expr=e}Wi(e,t){return W(e.value)!==W(t.value)||Z(e.value)||Z(t.value)?f.newValue(X):ze(e.value,t.value)==="EQ"?f.newValue(de):f.newValue({booleanValue:me(e.value,t.value)>0})}}class oh{constructor(e){this.expr=e}evaluate(e,t){throw new Error("Unimplemented")}}class uh{constructor(e){this.expr=e}evaluate(e,t){var s;I(this.expr.params.length===1,216);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"NULL":return f.Bi();case"ARRAY":{const i=((s=n.value.arrayValue)==null?void 0:s.values)??[];return f.newValue({arrayValue:{values:[...i].reverse()}})}default:return f.Mi()}}}class ch{constructor(e){this.expr=e}evaluate(e,t){return I(this.expr.params.length===2,52884),new Vo(new m("eq_any",[this.expr.params[1],this.expr.params[0]])).evaluate(e,t)}}class lh{constructor(e){this.expr=e}evaluate(e,t){var u,c,l,h;I(this.expr.params.length===2,1392);let n=!1;const s=b(this.expr.params[0]).evaluate(e,t);switch(s.type){case"ARRAY":break;case"NULL":n=!0;break;default:return f.Mi()}const i=b(this.expr.params[1]).evaluate(e,t);switch(i.type){case"ARRAY":break;case"NULL":n=!0;break;default:return f.Mi()}if(n)return f.Bi();const a=((c=(u=i.value)==null?void 0:u.arrayValue)==null?void 0:c.values)??[],o=((h=(l=s.value)==null?void 0:l.arrayValue)==null?void 0:h.values)??[];for(const d of a){let _=!1;n=!1;for(const y of o){switch(ye(d)&&ye(y)?"EQ":ze(d,y)){case"EQ":_=!0;break;case"NOT_EQ":case"TYPE_MISMATCH":break;case"NULL":n=!0;break;default:v(44613,{value:y,search:d})}if(_)break}if(!_)return f.newValue(X)}return f.newValue(de)}}class hh{constructor(e){this.expr=e}evaluate(e,t){var u,c,l,h;I(this.expr.params.length===2,2680);let n=!1;const s=b(this.expr.params[0]).evaluate(e,t);switch(s.type){case"ARRAY":break;case"NULL":n=!0;break;default:return f.Mi()}const i=b(this.expr.params[1]).evaluate(e,t);switch(i.type){case"ARRAY":break;case"NULL":n=!0;break;default:return f.Mi()}if(n)return f.Bi();const a=((c=(u=i.value)==null?void 0:u.arrayValue)==null?void 0:c.values)??[],o=((h=(l=s.value)==null?void 0:l.arrayValue)==null?void 0:h.values)??[];for(const d of o)for(const _ of a)switch(ye(d)&&ye(_)?"EQ":ze(d,_)){case"EQ":return f.newValue(de);case"NOT_EQ":case"TYPE_MISMATCH":break;case"NULL":n=!0;break;default:v(60403,{value:d,search:_})}return n?f.Bi():f.newValue(X)}}class fh{constructor(e){this.expr=e}evaluate(e,t){var s,i,a;I(this.expr.params.length===1,38605);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"NULL":return f.Bi();case"ARRAY":return f.newValue({integerValue:`${((a=(i=(s=n.value)==null?void 0:s.arrayValue)==null?void 0:i.values)==null?void 0:a.length)??0}`});default:return f.Mi()}}}class dh{constructor(e){this.expr=e}evaluate(e,t){throw new Error("Unimplemented")}}class mh{constructor(e){this.expr=e}evaluate(e,t){var s,i;I(this.expr.params.length===1,1508);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"NULL":return f.Bi();case"BYTES":{const a=(s=n.value)==null?void 0:s.bytesValue;if(typeof a=="string"){const o=q.fromBase64String(a).toUint8Array();return o.reverse(),f.newValue({bytesValue:q.fromUint8Array(o).toBase64()})}return f.newValue({bytesValue:new Uint8Array(a).reverse()})}case"STRING":{const a=(i=n.value)==null?void 0:i.stringValue,o=new Intl.__PRIVATE_Segmenter(void 0,{granularity:"grapheme"}).segment(a),u=Array.from(o,c=>c.segment).reverse();return f.newValue({stringValue:u.join("")})}default:return f.Mi()}}}class ph{constructor(e){this.expr=e}evaluate(e,t){throw new Error("Unimplemented")}}class _h{constructor(e){this.expr=e}evaluate(e,t){throw new Error("Unimplemented")}}class gh{constructor(e){this.expr=e}evaluate(e,t){I(this.expr.params.length===1,19400);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"NULL":return f.Bi();case"STRING":{const s=(function(a){let o=0;for(let u=0;u<a.length;u++){const c=a.codePointAt(u);if(c===void 0)return;if(c<=65535)if(c>=55296&&c<=57343)if(c<=56319){const l=a.codePointAt(u+1);l!==void 0&&l>=56320&&l<=57343?(o+=1,u++):o+=1}else o+=1;else o+=1;else{if(!(c<=1114111))return;o+=1,u++}}return o})(n.value.stringValue);return s===void 0?f.Mi():f.newValue({integerValue:s})}default:return f.Mi()}}}class yh{constructor(e){this.expr=e}evaluate(e,t){var s,i;I(this.expr.params.length===1,8486);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"BYTES":{const a=(s=n.value)==null?void 0:s.bytesValue;return typeof a=="string"?f.newValue({integerValue:q.fromBase64String(a).toUint8Array().length}):f.newValue({integerValue:new Uint8Array(a).length})}case"STRING":{const a=(function(u){let c=0;for(let l=0;l<u.length;l++){const h=u.codePointAt(l);if(h===void 0)return;if(h>=55296&&h<=57343){if(!(h<=56319))return;{const d=u.codePointAt(l+1);if(d===void 0||!(d>=56320&&d<=57343))return;c+=4,l++}}else if(h<=127)c+=1;else if(h<=2047)c+=2;else if(h<=65535)c+=3;else{if(!(h<=1114111))return;c+=4,l++}}return c})((i=n.value)==null?void 0:i.stringValue);return a===void 0?f.Mi():f.newValue({integerValue:a})}case"NULL":return f.Bi();default:return f.Mi()}}}class Gt{constructor(e){this.expr=e}evaluate(e,t){var a,o;I(this.expr.params.length===2,39773,`${this.expr.name}() function should have exactly two parameters`);let n=!1;const s=b(this.expr.params[0]).evaluate(e,t);switch(s.type){case"STRING":break;case"NULL":n=!0;break;default:return f.Mi()}const i=b(this.expr.params[1]).evaluate(e,t);switch(i.type){case"STRING":break;case"NULL":n=!0;break;default:return f.Mi()}return n?f.Bi():this.Gi((a=s.value)==null?void 0:a.stringValue,(o=i.value)==null?void 0:o.stringValue)}}class Eh extends Gt{Gi(e,t){try{const n=(function(a){let o="";for(let u=0;u<a.length;u++){const c=a.charAt(u);switch(c){case"_":o+=".";break;case"%":o+=".*";break;case"\\":case".":case"*":case"?":case"+":case"^":case"$":case"|":case"(":case")":case"[":case"]":case"{":case"}":o+="\\"+c;break;default:o+=c}}return"^"+o+"$"})(t),s=hs.compile(n);return f.newValue({booleanValue:s.matches(e)})}catch(n){return ve(`Invalid LIKE pattern converted to regex: ${t}, returning error. Error: ${n}`),f.Mi()}}}class Th extends Gt{Gi(e,t){try{const n=hs.compile(t);return f.newValue({booleanValue:n.test(e)})}catch{return ve(`Invalid regex pattern found in regex_contains: ${t}, returning error`),f.Mi()}}}class wh extends Gt{Gi(e,t){try{return f.newValue({booleanValue:hs.compile(t).matches(e)})}catch{return ve(`Invalid regex pattern found in regex_match: ${t}, returning error`),f.Mi()}}}class Ih extends Gt{Gi(e,t){return f.newValue({booleanValue:e.includes(t)})}}class Vh extends Gt{Gi(e,t){return f.newValue({booleanValue:e.startsWith(t)})}}class vh extends Gt{Gi(e,t){return f.newValue({booleanValue:e.endsWith(t)})}}class Ah{constructor(e){this.expr=e}evaluate(e,t){var s,i;I(this.expr.params.length===1,29079);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"STRING":return f.newValue({stringValue:(i=(s=n.value)==null?void 0:s.stringValue)==null?void 0:i.toLowerCase()});case"NULL":return f.Bi();default:return f.Mi()}}}class Rh{constructor(e){this.expr=e}evaluate(e,t){var s,i;I(this.expr.params.length===1,60487);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"STRING":return f.newValue({stringValue:(i=(s=n.value)==null?void 0:s.stringValue)==null?void 0:i.toUpperCase()});case"NULL":return f.Bi();default:return f.Mi()}}}class Ph{constructor(e){this.expr=e}evaluate(e,t){var s,i;I(this.expr.params.length===1,28544);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"STRING":return f.newValue({stringValue:(i=(s=n.value)==null?void 0:s.stringValue)==null?void 0:i.trim()});case"NULL":return f.Bi();default:return f.Mi()}}}class bh{constructor(e){this.expr=e}evaluate(e,t){const n=this.expr.params.map(a=>b(a).evaluate(e,t));let s="",i=!1;for(const a of n)switch(a.type){case"STRING":s+=a.value.stringValue;break;case"NULL":i=!0;break;default:return f.Mi()}return i?f.Bi():f.newValue({stringValue:s})}}class xh{constructor(e){this.expr=e}evaluate(e,t){var a,o,u,c;I(this.expr.params.length===2,4483);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"UNSET":return f.Ni();case"MAP":break;default:return f.Mi()}const s=b(this.expr.params[1]).evaluate(e,t);if(s.type!=="STRING")return f.Mi();const i=(c=(o=(a=n.value)==null?void 0:a.mapValue)==null?void 0:o.fields)==null?void 0:c[(u=s.value)==null?void 0:u.stringValue];return i===void 0?f.Ni():f.newValue(i)}}class Ks{constructor(e){this.expr=e}evaluate(e,t){var c,l;I(this.expr.params.length===2,25231,`${this.expr.name}() function should have exactly 2 params`);let n=!1;const s=b(this.expr.params[0]).evaluate(e,t);switch(s.type){case"VECTOR":break;case"NULL":n=!0;break;default:return f.Mi()}const i=b(this.expr.params[1]).evaluate(e,t);switch(i.type){case"VECTOR":break;case"NULL":n=!0;break;default:return f.Mi()}if(n)return f.Bi();const a=Yr(s.value),o=Yr(i.value);if(a===void 0||o===void 0||((c=a.values)==null?void 0:c.length)!==((l=o.values)==null?void 0:l.length))return f.Mi();const u=this.ji(a,o);return u===void 0||isNaN(u)?f.Mi():f.newValue({doubleValue:u})}}class Sh extends Ks{ji(e,t){const n=(e==null?void 0:e.values)??[],s=(t==null?void 0:t.values)??[];if(n.length===0)return;let i=0,a=0,o=0;for(let c=0;c<n.length;c++){if(!$e(n[c])||!$e(s[c]))return;const l=ne(n[c]),h=ne(s[c]);i+=l*h,a+=l*l,o+=h*h}const u=Math.sqrt(a)*Math.sqrt(o);if(u!==0)return 1-Math.max(-1,Math.min(1,i/u))}}class Ch extends Ks{ji(e,t){const n=(e==null?void 0:e.values)??[],s=(t==null?void 0:t.values)??[];if(n.length===0)return 0;let i=0;for(let a=0;a<n.length;a++){if(!$e(n[a])||!$e(s[a]))return;i+=ne(n[a])*ne(s[a])}return i}}class Nh extends Ks{ji(e,t){const n=(e==null?void 0:e.values)??[],s=(t==null?void 0:t.values)??[];if(n.length===0)return 0;let i=0;for(let a=0;a<n.length;a++){if(!$e(n[a])||!$e(s[a]))return;const o=ne(n[a]),u=ne(s[a]);i+=Math.pow(o-u,2)}return Math.sqrt(i)}}class Dh{constructor(e){this.expr=e}evaluate(e,t){var s;I(this.expr.params.length===1,39044);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"VECTOR":{const i=Yr(n.value);return f.newValue({integerValue:((s=i==null?void 0:i.values)==null?void 0:s.length)??0})}case"NULL":return f.Bi();default:return f.Mi()}}}const Pn=BigInt(-62135596800),bn=BigInt(253402300799),fr=BigInt(1e3),He=BigInt(1e6),kh=Pn*fr,Mh=bn*fr+BigInt(999),Lh=Pn*He,Oh=bn*He+BigInt(999999);function js(r){return r>=Lh&&r<=Oh}function vo(r){return r>=Pn&&r<=bn}function xn(r,e){const t=BigInt(r);return!(t<Pn||t>bn)&&!(e<0||e>=1e9)&&(t!==Pn||e===0)&&!(t===bn&&e>999999999)}function Ao(r,e){return e<0?{seconds:r-1,nanos:e+1e9}:{seconds:r,nanos:e}}function Gs(r){return BigInt(r.seconds)*He+BigInt(Math.trunc(r.nanoseconds/1e3))}class Ws{constructor(e){this.expr=e}evaluate(e,t){I(this.expr.params.length===1,49262,`${this.expr.name}() function should have exactly one parameter`);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"INT":return this.toTimestamp(BigInt(n.value.integerValue));case"NULL":return f.Bi();default:return f.Mi()}}}class Uh extends Ws{toTimestamp(e){if(!js(e))return f.Mi();let t=Number(e/He),n=Number(e%He*BigInt(1e3));const s=Ao(t,n);return t=s.seconds,n=s.nanos,xn(t,n)?f.newValue({timestampValue:{seconds:t,nanos:n}}):f.Mi()}}class Fh extends Ws{toTimestamp(e){if(!(function(a){return a>=kh&&a<=Mh})(e))return f.Mi();let t=Number(e/fr),n=Number(e%fr*BigInt(1e6));const s=Ao(t,n);return t=s.seconds,n=s.nanos,xn(t,n)?f.newValue({timestampValue:{seconds:t,nanos:n}}):f.Mi()}}class Bh extends Ws{toTimestamp(e){if(!vo(e))return f.Mi();const t=Number(e);return f.newValue({timestampValue:{seconds:t,nanos:0}})}}class Qs{constructor(e){this.expr=e}evaluate(e,t){I(this.expr.params.length===1,1265,`${this.expr.name}() function should have exactly one parameter`);const n=b(this.expr.params[0]).evaluate(e,t);switch(n.type){case"TIMESTAMP":break;case"NULL":return f.Bi();default:return f.Mi()}const s=As(n.value.timestampValue);return xn(s.seconds,s.nanoseconds)?this.zi(s):f.Mi()}}class qh extends Qs{zi(e){const t=Gs(e);return js(t)?f.newValue({integerValue:`${t.toString()}`}):f.Mi()}}class $h extends Qs{zi(e){const t=Gs(e),n=t/BigInt(1e3),s=t%BigInt(1e3);return n>BigInt(0)||s===BigInt(0)?f.newValue({integerValue:n.toString()}):f.newValue({integerValue:(n-BigInt(1)).toString()})}}class zh extends Qs{zi(e){const t=BigInt(e.seconds);return vo(t)?f.newValue({integerValue:t.toString()}):f.Mi()}}class Ro{constructor(e){this.expr=e}evaluate(e,t){I(this.expr.params.length===3,2775,`${this.expr.name}() function should have exactly 3 parameters`);let n=!1;const s=b(this.expr.params[0]).evaluate(e,t);switch(s.type){case"TIMESTAMP":break;case"NULL":n=!0;break;default:return f.Mi()}const i=b(this.expr.params[1]).evaluate(e,t);let a;switch(i.type){case"STRING":if(a=(function(O){switch(O){case"microsecond":return"microsecond";case"millisecond":return"millisecond";case"second":return"second";case"minute":return"minute";case"hour":return"hour";case"day":return"day";default:return}})(i.value.stringValue),a===void 0)return f.Mi();break;case"NULL":n=!0;break;default:return f.Mi()}const o=b(this.expr.params[2]).evaluate(e,t);switch(o.type){case"INT":break;case"NULL":n=!0;break;default:return f.Mi()}if(n)return f.Bi();const u=BigInt(o.value.integerValue);let c;try{switch(a){case"microsecond":c=u;break;case"millisecond":c=u*BigInt(1e3);break;case"second":c=u*BigInt(1e6);break;case"minute":c=u*BigInt(6e7);break;case"hour":c=u*BigInt(36e8);break;case"day":c=u*BigInt(864e8);break;default:return f.Mi()}if(a!=="microsecond"&&u!==BigInt(0)&&c/u!==BigInt(this.Hi(a)))return f.Mi()}catch(k){return ve(`Error during timestamp arithmetic: ${k}`),f.Mi()}const l=As(s.value.timestampValue);if(!xn(l.seconds,l.nanoseconds))return f.Mi();const h=Gs(l),d=this.Ji(h,c);if(!js(d))return f.Mi();const _=Number(d/He),y=d%He,x=Number((y<0?y+He:y)*BigInt(1e3)),P=y<0?_-1:_;return xn(P,x)?f.newValue({timestampValue:{seconds:P,nanos:x}}):f.Mi()}Hi(e){switch(e){case"millisecond":return 1e3;case"second":return 1e6;case"minute":return 6e7;case"hour":return 36e8;case"day":return 864e8;default:return 1}}}class Kh extends Ro{Ji(e,t){return e+t}}class jh extends Ro{Ji(e,t){return e-t}}function Sn(r){if((r=Io(r))instanceof On)return`fld(${r.fieldName})`;if(r instanceof Kt)return`cst(${(function(t){return t===null?"null":typeof t=="number"?t.toString():typeof t=="string"?`"${t}"`:t instanceof j?`ref(${t.path})`:t instanceof fe?`vec(${JSON.stringify(t)})`:JSON.stringify(t)})(r.value)})`;if(r instanceof m)return`fn(${r.name},[${r.params.map(Sn).join(",")}])`;if(r.expressionType==="ListOfExpressions")return`list([${r.fi.map(Sn).join(",")}])`;throw new Error(`Unrecognized expr ${JSON.stringify(r,null,2)}`)}function Gh(r){if(r instanceof Eo)return`${r._name}(${Gn(r.fields)})`;if(r instanceof To){let e=`${r._name}(${Gn(r.accumulators)})`;return r.groups.size>0&&(e+=`grouping(${Gn(r.groups)})`),e}if(r instanceof wo)return`${r._name}(${Gn(r.groups)})`;if(r instanceof xr)return`${r._name}(${r.gi})`;if(r instanceof Sr)return`${r._name}(${r.collectionId})`;if(r instanceof Os)return`${r._name}()`;if(r instanceof Us)return`${r._name}(${r.yi.sort()})`;if(r instanceof Fs)return`${r._name}(${Sn(r.condition)})`;if(r instanceof Rn)return`${r._name}(${r.limit})`;if(r instanceof Bs)return`${r._name}(${(function(t){return t.map(n=>`${Sn(n.expr)}${n.direction}`).join(",")})(r.orderings)})`;throw new Error(`Unrecognized stage ${r._name}`)}function Gn(r){return`${Array.from(r.entries()).sort().map(([e,t])=>`${e}=${Sn(t)}`).join(",")}`}function Be(r){return r.stages.map(e=>Gh(e)).join("|")}function Po(r,e){return Be(r)===Be(e)}function H(r){return r instanceof le}function ji(r){return H(r)?Be(r):sn(r)}function bo(r){return H(r)?Be(r):(function(t){return`${Ua(Se(t))}|lt:${t.limitType}`})(r)}function Dr(r,e){return r instanceof le&&e instanceof le?Po(r,e):!(r instanceof le&&!(e instanceof le)||!(r instanceof le)&&e instanceof le)&&ic(r,e)}function xo(r){return ut(r)?Be(r):Ua(r)}function So(r,e){return r instanceof le&&e instanceof le?Po(r,e):!(r instanceof le&&!(e instanceof le)||!(r instanceof le)&&e instanceof le)&&Fa(r,e)}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Wh{constructor(e,t,n,s){this.batchId=e,this.localWriteTime=t,this.baseMutations=n,this.mutations=s}applyToRemoteDocument(e,t){const n=t.mutationResults;for(let s=0;s<this.mutations.length;s++){const i=this.mutations[s];i.key.isEqual(e.key)&&Fu(i,e,n[s])}}applyToLocalView(e,t){for(const n of this.baseMutations)n.key.isEqual(e.key)&&(t=nn(n,e,t,this.localWriteTime));for(const n of this.mutations)n.key.isEqual(e.key)&&(t=nn(n,e,t,this.localWriteTime));return t}applyToLocalDocumentSet(e,t){const n=Ka();return this.mutations.forEach(s=>{const i=e.get(s.key),a=i.overlayedDocument;let o=this.applyToLocalView(a,i.mutatedFields);o=t.has(s.key)?null:o;const u=xa(a,o);u!==null&&n.set(s.key,u),a.isValidDocument()||a.convertToNoDocument(S.min())}),n}keys(){return this.mutations.reduce((e,t)=>e.add(t.key),D())}isEqual(e){return this.batchId===e.batchId&&Dt(this.mutations,e.mutations,(t,n)=>Ii(t,n))&&Dt(this.baseMutations,e.baseMutations,(t,n)=>Ii(t,n))}}class Hs{constructor(e,t,n,s){this.batch=e,this.commitVersion=t,this.mutationResults=n,this.docVersions=s}static from(e,t,n){I(e.mutations.length===n.length,58842,{Yi:e.mutations.length,Zi:n.length});let s=(function(){return lc})();const i=e.mutations;for(let a=0;a<i.length;a++)s=s.insert(i[a].key,n[a].version);return new Hs(e,t,n,s)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Co="";function Qh(r){let e="";for(let t=0;t<r.length;t++)e.length>0&&(e=Gi(e)),e=Hh(r.get(t),e);return Gi(e)}function Hh(r,e){let t=e;const n=r.length;for(let s=0;s<n;s++){const i=r.charAt(s);switch(i){case"\0":t+="";break;case Co:t+="";break;default:t+=i}}return t}function Gi(r){return r+Co+""}/**
 * @license
 * Copyright 2022 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Yh{constructor(e,t){this.largestBatchId=e,this.mutation=t}getKey(){return this.mutation.key}isEqual(e){return e!==null&&this.mutation===e.mutation}toString(){return`Overlay{
      largestBatchId: ${this.largestBatchId},
      mutation: ${this.mutation.toString()}
    }`}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Fe{constructor(e,t,n,s,i=S.min(),a=S.min(),o=q.EMPTY_BYTE_STRING,u=null){this.target=e,this.targetId=t,this.purpose=n,this.sequenceNumber=s,this.snapshotVersion=i,this.lastLimboFreeSnapshotVersion=a,this.resumeToken=o,this.expectedCount=u}withSequenceNumber(e){return new Fe(this.target,this.targetId,this.purpose,e,this.snapshotVersion,this.lastLimboFreeSnapshotVersion,this.resumeToken,this.expectedCount)}withResumeToken(e,t){return new Fe(this.target,this.targetId,this.purpose,this.sequenceNumber,t,this.lastLimboFreeSnapshotVersion,e,null)}withExpectedCount(e){return new Fe(this.target,this.targetId,this.purpose,this.sequenceNumber,this.snapshotVersion,this.lastLimboFreeSnapshotVersion,this.resumeToken,e)}withLastLimboFreeSnapshotVersion(e){return new Fe(this.target,this.targetId,this.purpose,this.sequenceNumber,this.snapshotVersion,e,this.resumeToken,this.expectedCount)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Jh{constructor(e){this.es=e}}function Xh(r){const e=Pc({parent:r.parent,structuredQuery:r.structuredQuery});return r.limitType==="LAST"?Xr(e,e.limit,"L"):e}/**
 * @license
 * Copyright 2019 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Zh{constructor(){this.f_=new ef}addToCollectionParentIndex(e,t){return this.f_.add(t),p.resolve()}getCollectionParents(e,t){return p.resolve(this.f_.getEntries(t))}addFieldIndex(e,t){return p.resolve()}deleteFieldIndex(e,t){return p.resolve()}deleteAllFieldIndexes(e){return p.resolve()}createTargetIndexes(e,t){return p.resolve()}getDocumentsMatchingTarget(e,t){return p.resolve(null)}getIndexType(e,t){return p.resolve(0)}getFieldIndexes(e,t){return p.resolve([])}getNextCollectionGroupToUpdate(e){return p.resolve(null)}getMinOffset(e,t){return p.resolve(Ze.min())}getMinOffsetFromCollectionGroup(e,t){return p.resolve(Ze.min())}updateCollectionGroup(e,t,n){return p.resolve()}updateIndexEntries(e,t){return p.resolve()}}class ef{constructor(){this.index={}}add(e){const t=e.lastSegment(),n=e.popLast(),s=this.index[t]||new G(U.comparator),i=!s.has(n);return this.index[t]=s.add(n),i}has(e){const t=e.lastSegment(),n=e.popLast(),s=this.index[t];return s&&s.has(n)}getEntries(e){return(this.index[e]||new G(U.comparator)).toArray()}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class nt{constructor(e){this.W_=e}next(){return this.W_+=2,this.W_}static G_(){return new nt(0)}static j_(){return new nt(-1)}}// Copyright 2024 Google LLC* @license
function No(r,e){var n;let t=e;for(const s of r.stages)t=nf({serializer:r.serializer,serverTimestampBehavior:(n=r.listenOptions)==null?void 0:n.serverTimestampBehavior},s,t);return t}function kr(r,e){return No(r,[e]).length>0}function tf(r,e){return H(r)?kr(r,e):Ir(r,e)}function nf(r,e,t){if(e instanceof xr)return(function(s,i,a){return a.filter(o=>o.isFoundDocument()&&`/${o.key.getCollectionPath().canonicalString()}`===i.gi)})(0,e,t);if(e instanceof Fs)return(function(s,i,a){return a.filter(o=>{const u=un(b(i.condition).evaluate(s,o));return u!==void 0&&Ie(u,de)})})(r,e,t);if(e instanceof Sr)return(function(s,i,a){return a.filter(o=>o.isFoundDocument()&&o.key.getCollectionPath().lastSegment()===i.collectionId)})(0,e,t);if(e instanceof Os)return(function(s,i,a){return a.filter(o=>o.isFoundDocument())})(0,0,t);if(e instanceof Us)return(function(s,i,a){return a.filter(o=>o.isFoundDocument()&&i.wi.has(o.key.path.toStringWithLeadingSlash()))})(0,e,t);if(e instanceof Rn)return(function(s,i,a){return a.slice(0,i.limit)})(0,e,t);if(e instanceof Bs)return(function(s,i,a){const o=i.orderings.map(u=>({no:b(u.expr),direction:u.direction}));return[...a].sort((u,c)=>{for(const{no:l,direction:h}of o){const d=un(l.evaluate(s,u)),_=un(l.evaluate(s,c)),y=me(d??Lt,_??Lt);if(y!==0)return h==="ascending"?y:-y}return 0})})(r,e,t);throw new Error(`Unknown stage: ${e._name}`)}function is(r){const e=(function(n){for(let s=n.stages.length-1;s>=0;s--){const i=n.stages[s];if(i instanceof Bs)return i.orderings}throw new Error("Pipeline must contain at least one Sort stage")})(r);return(t,n)=>{for(const s of e){const i=un(b(s.expr).evaluate({serializer:r.serializer},t)),a=un(b(s.expr).evaluate({serializer:r.serializer},n)),o=me(i||Lt,a||Lt);if(o!==0)return s.direction==="ascending"?o:-o}return 0}}function Kr(r){for(let e=r.stages.length-1;e>=0;e--){const t=r.stages[e];if(t instanceof Rn)return{limit:t.limit}}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class rf{constructor(){this.changes=new wt(e=>e.toString(),(e,t)=>e.isEqual(t)),this.changesApplied=!1}addEntry(e){this.assertNotApplied(),this.changes.set(e.key,e)}removeEntry(e,t){this.assertNotApplied(),this.changes.set(e,ae.newInvalidDocument(e).setReadTime(t))}getEntry(e,t){this.assertNotApplied();const n=this.changes.get(t);return n!==void 0?p.resolve(n):this.getFromCache(e,t)}getEntries(e,t){return this.getAllFromCache(e,t)}apply(e){return this.assertNotApplied(),this.changesApplied=!0,this.applyChanges(e)}assertNotApplied(){}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *//**
 * @license
 * Copyright 2022 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class sf{constructor(e,t){this.overlayedDocument=e,this.mutatedFields=t}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class af{constructor(e,t,n,s){this.remoteDocumentCache=e,this.mutationQueue=t,this.documentOverlayCache=n,this.indexManager=s}getDocument(e,t){let n=null;return this.documentOverlayCache.getOverlay(e,t).next(s=>(n=s,this.remoteDocumentCache.getEntry(e,t))).next(s=>(n!==null&&nn(n.mutation,s,ge.empty(),L.now()),s))}getDocuments(e,t){return this.remoteDocumentCache.getEntries(e,t).next(n=>this.getLocalViewOfDocuments(e,n,D()).next(()=>n))}getLocalViewOfDocuments(e,t,n=D()){const s=je();return this.populateOverlays(e,s,t).next(()=>this.computeViews(e,t,s,n).next(i=>{let a=Pt();return i.forEach((o,u)=>{a=a.insert(o,u.overlayedDocument)}),a}))}getOverlayedDocuments(e,t){const n=je();return this.populateOverlays(e,n,t).next(()=>this.computeViews(e,t,n,D()))}populateOverlays(e,t,n){const s=[];return n.forEach(i=>{t.has(i)||s.push(i)}),this.documentOverlayCache.getOverlays(e,s).next(i=>{i.forEach((a,o)=>{t.set(a,o)})})}computeViews(e,t,n,s){let i=he();const a=an(),o=(function(){return an()})();return t.forEach((u,c)=>{const l=n.get(c.key);s.has(c.key)&&(l===void 0||l.mutation instanceof at)?i=i.insert(c.key,c):l!==void 0?(a.set(c.key,l.mutation.getFieldMask()),nn(l.mutation,c,l.mutation.getFieldMask(),L.now())):a.set(c.key,ge.empty())}),this.recalculateAndSaveOverlays(e,i).next(u=>(u.forEach((c,l)=>a.set(c,l)),t.forEach((c,l)=>o.set(c,new sf(l,a.get(c)??null))),o))}recalculateAndSaveOverlays(e,t){const n=an();let s=new B((a,o)=>a-o),i=D();return this.mutationQueue.getAllMutationBatchesAffectingDocumentKeys(e,t).next(a=>{for(const o of a)o.keys().forEach(u=>{const c=t.get(u);if(c===null)return;let l=n.get(u)||ge.empty();l=o.applyToLocalView(c,l),n.set(u,l);const h=(s.get(o.batchId)||D()).add(u);s=s.insert(o.batchId,h)})}).next(()=>{const a=[],o=s.getReverseIterator();for(;o.hasNext();){const u=o.getNext(),c=u.key,l=u.value,h=Ka();l.forEach(d=>{if(!i.has(d)){const _=xa(t.get(d),n.get(d));_!==null&&h.set(d,_),i=i.add(d)}}),a.push(this.documentOverlayCache.saveOverlays(e,c,h))}return p.waitFor(a)}).next(()=>n)}recalculateAndSaveOverlaysForDocumentKeys(e,t){return this.remoteDocumentCache.getEntries(e,t).next(n=>this.recalculateAndSaveOverlays(e,n))}getDocumentsMatchingQuery(e,t,n,s){return H(t)?this.getDocumentsMatchingPipeline(e,t,n,s):nc(t)?this.getDocumentsMatchingDocumentQuery(e,t.path):rc(t)?this.getDocumentsMatchingCollectionGroupQuery(e,t,n,s):this.getDocumentsMatchingCollectionQuery(e,t,n,s)}getNextDocuments(e,t,n,s){return this.remoteDocumentCache.getAllFromCollectionGroup(e,t,n,s).next(i=>{const a=s-i.size>0?this.documentOverlayCache.getOverlaysForCollectionGroup(e,t,n.largestBatchId,s-i.size):p.resolve(je());let o=In,u=i;return a.next(c=>p.forEach(c,(l,h)=>(o<h.largestBatchId&&(o=h.largestBatchId),i.get(l)?p.resolve():this.remoteDocumentCache.getEntry(e,l).next(d=>{u=u.insert(l,d)}))).next(()=>this.populateOverlays(e,c,i)).next(()=>this.computeViews(e,u,c,D())).next(l=>({batchId:o,changes:za(l)})))})}getDocumentsMatchingDocumentQuery(e,t){return this.getDocument(e,new A(t)).next(n=>{let s=Pt();return n.isFoundDocument()&&(s=s.insert(n.key,n)),s})}getDocumentsMatchingCollectionGroupQuery(e,t,n,s){const i=t.collectionGroup;let a=Pt();return this.indexManager.getCollectionParents(e,i).next(o=>p.forEach(o,u=>{const c=(function(h,d){return new wr(d,null,h.explicitOrderBy.slice(),h.filters.slice(),h.limit,h.limitType,h.startAt,h.endAt)})(t,u.child(i));return this.getDocumentsMatchingCollectionQuery(e,c,n,s).next(l=>{l.forEach((h,d)=>{a=a.insert(h,d)})})}).next(()=>a))}getDocumentsMatchingCollectionQuery(e,t,n,s){let i;return this.documentOverlayCache.getOverlaysForCollection(e,t.path,n.largestBatchId).next(a=>(i=a,this.remoteDocumentCache.getDocumentsMatchingQuery(e,t,n,i,s))).next(a=>this.retrieveMatchingLocalDocuments(i,a,o=>Ir(t,o)))}getDocumentsMatchingPipeline(e,t,n,s){if(Qe(t)==="collection_group"){const i=$s(t);let a=Pt();return this.indexManager.getCollectionParents(e,i).next(o=>p.forEach(o,u=>{const c=(function(h,d){const _=h.stages.map(y=>y instanceof Sr?new xr(d.canonicalString(),{}):y);return new le(h.serializer,_)})(t,u.child(i));return this.getDocumentsMatchingPipeline(e,c,n,s).next(l=>{l.forEach((h,d)=>{a=a.insert(h,d)})})}).next(()=>a))}{let i;return this.getOverlaysForPipeline(e,t,n.largestBatchId).next(a=>{switch(i=a,Qe(t)){case"collection":return this.remoteDocumentCache.getDocumentsMatchingQuery(e,t,n,i,s);case"documents":let o=D();for(const u of ss(t))o=o.add(A.fromPath(u));return this.remoteDocumentCache.getEntries(e,o);case"database":return this.remoteDocumentCache.getAllEntries(e);default:throw new w("invalid-argument",`Invalid pipeline source to execute offline: ${Be(t)}`)}}).next(a=>this.retrieveMatchingLocalDocuments(i,a,o=>kr(t,o)))}}retrieveMatchingLocalDocuments(e,t,n){e.forEach((i,a)=>{const o=a.getKey();t.get(o)===null&&(t=t.insert(o,ae.newInvalidDocument(o)))});let s=Pt();return t.forEach((i,a)=>{const o=e.get(i);o!==void 0&&nn(o.mutation,a,ge.empty(),L.now()),n(a)&&(s=s.insert(i,a))}),s}getOverlaysForPipeline(e,t,n){switch(Qe(t)){case"collection":return this.documentOverlayCache.getOverlaysForCollection(e,U.fromString(Cr(t)),n);case"collection_group":throw new w("invalid-argument",`Unexpected collection group pipeline: ${Be(t)}`);case"documents":return this.documentOverlayCache.getOverlays(e,ss(t).map(s=>A.fromPath(s)));case"database":return this.documentOverlayCache.getAllOverlays(e,n);default:throw new w("invalid-argument",`Failed to get overlays for pipeline: ${Be(t)}`)}}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class of{constructor(e){this.serializer=e,this.lo=new Map,this.Eo=new Map}getBundleMetadata(e,t){return p.resolve(this.lo.get(t))}saveBundleMetadata(e,t){return this.lo.set(t.id,(function(s){return{id:s.id,version:s.version,createTime:Ce(s.createTime)}})(t)),p.resolve()}getNamedQuery(e,t){return p.resolve(this.Eo.get(t))}saveNamedQuery(e,t){return this.Eo.set(t.name,(function(s){return{name:s.name,query:Xh(s.bundledQuery),readTime:Ce(s.readTime)}})(t)),p.resolve()}}/**
 * @license
 * Copyright 2022 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class uf{constructor(){this.overlays=new B(A.comparator),this.ho=new Map}getOverlay(e,t){return p.resolve(this.overlays.get(t))}getOverlays(e,t){const n=je();return p.forEach(t,s=>this.getOverlay(e,s).next(i=>{i!==null&&n.set(s,i)})).next(()=>n)}getAllOverlays(e,t){const n=je();return this.overlays.forEach((s,i)=>{i.largestBatchId>t&&n.set(s,i)}),p.resolve(n)}saveOverlays(e,t,n){return n.forEach((s,i)=>{this.hs(e,t,i)}),p.resolve()}removeOverlaysForBatchId(e,t,n){const s=this.ho.get(n);return s!==void 0&&(s.forEach(i=>this.overlays=this.overlays.remove(i)),this.ho.delete(n)),p.resolve()}getOverlaysForCollection(e,t,n){const s=je(),i=t.length+1,a=new A(t.child("")),o=this.overlays.getIteratorFrom(a);for(;o.hasNext();){const u=o.getNext().value,c=u.getKey();if(!t.isPrefixOf(c.path))break;c.path.length===i&&u.largestBatchId>n&&s.set(u.getKey(),u)}return p.resolve(s)}getOverlaysForCollectionGroup(e,t,n,s){let i=new B((c,l)=>c-l);const a=this.overlays.getIterator();for(;a.hasNext();){const c=a.getNext().value;if(c.getKey().getCollectionGroup()===t&&c.largestBatchId>n){let l=i.get(c.largestBatchId);l===null&&(l=je(),i=i.insert(c.largestBatchId,l)),l.set(c.getKey(),c)}}const o=je(),u=i.getIterator();for(;u.hasNext()&&(u.getNext().value.forEach((c,l)=>o.set(c,l)),!(o.size()>=s)););return p.resolve(o)}hs(e,t,n){const s=this.overlays.get(n.key);if(s!==null){const a=this.ho.get(s.largestBatchId).delete(n.key);this.ho.set(s.largestBatchId,a)}this.overlays=this.overlays.insert(n.key,new Yh(t,n));let i=this.ho.get(t);i===void 0&&(i=D(),this.ho.set(t,i)),this.ho.set(t,i.add(n.key))}}/**
 * @license
 * Copyright 2024 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class cf{constructor(){this.sessionToken=q.EMPTY_BYTE_STRING}getSessionToken(e){return p.resolve(this.sessionToken)}setSessionToken(e,t){return this.sessionToken=t,p.resolve()}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Ys{constructor(){this.To=new G(J.Po),this.Io=new G(J.Ro)}isEmpty(){return this.To.isEmpty()}addReference(e,t){const n=new J(e,t);this.To=this.To.add(n),this.Io=this.Io.add(n)}Ao(e,t){e.forEach(n=>this.addReference(n,t))}removeReference(e,t){this.Vo(new J(e,t))}fo(e,t){e.forEach(n=>this.removeReference(n,t))}mo(e){const t=new A(new U([])),n=new J(t,e),s=new J(t,e+1),i=[];return this.Io.forEachInRange([n,s],a=>{this.Vo(a),i.push(a.key)}),i}po(){this.To.forEach(e=>this.Vo(e))}Vo(e){this.To=this.To.delete(e),this.Io=this.Io.delete(e)}yo(e){const t=new A(new U([])),n=new J(t,e),s=new J(t,e+1);let i=D();return this.Io.forEachInRange([n,s],a=>{i=i.add(a.key)}),i}containsKey(e){const t=new J(e,0),n=this.To.firstAfterOrEqual(t);return n!==null&&e.isEqual(n.key)}}class J{constructor(e,t){this.key=e,this.wo=t}static Po(e,t){return A.comparator(e.key,t.key)||N(e.wo,t.wo)}static Ro(e,t){return N(e.wo,t.wo)||A.comparator(e.key,t.key)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class lf{constructor(e,t){this.indexManager=e,this.referenceDelegate=t,this.mutationQueue=[],this.ss=1,this.bo=new G(J.Po)}checkEmpty(e){return p.resolve(this.mutationQueue.length===0)}addMutationBatch(e,t,n,s){const i=this.ss;this.ss++,this.mutationQueue.length>0&&this.mutationQueue[this.mutationQueue.length-1];const a=new Wh(i,t,n,s);this.mutationQueue.push(a);for(const o of s)this.bo=this.bo.add(new J(o.key,i)),this.indexManager.addToCollectionParentIndex(e,o.key.path.popLast());return p.resolve(a)}lookupMutationBatch(e,t){return p.resolve(this.So(t))}getNextMutationBatchAfterBatchId(e,t){const n=t+1,s=this.xo(n),i=s<0?0:s;return p.resolve(this.mutationQueue.length>i?this.mutationQueue[i]:null)}getHighestUnacknowledgedBatchId(){return p.resolve(this.mutationQueue.length===0?_s:this.ss-1)}getAllMutationBatches(e){return p.resolve(this.mutationQueue.slice())}getAllMutationBatchesAffectingDocumentKey(e,t){const n=new J(t,0),s=new J(t,Number.POSITIVE_INFINITY),i=[];return this.bo.forEachInRange([n,s],a=>{const o=this.So(a.wo);i.push(o)}),p.resolve(i)}getAllMutationBatchesAffectingDocumentKeys(e,t){let n=new G(N);return t.forEach(s=>{const i=new J(s,0),a=new J(s,Number.POSITIVE_INFINITY);this.bo.forEachInRange([i,a],o=>{n=n.add(o.wo)})}),p.resolve(this.vo(n))}getAllMutationBatchesAffectingQuery(e,t){const n=t.path,s=n.length+1;let i=n;A.isDocumentKey(i)||(i=i.child(""));const a=new J(new A(i),0);let o=new G(N);return this.bo.forEachWhile(u=>{const c=u.key.path;return!!n.isPrefixOf(c)&&(c.length===s&&(o=o.add(u.wo)),!0)},a),p.resolve(this.vo(o))}vo(e){const t=[];return e.forEach(n=>{const s=this.So(n);s!==null&&t.push(s)}),t}removeMutationBatch(e,t){I(this.Do(t.batchId,"removed")===0,55003),this.mutationQueue.shift();let n=this.bo;return p.forEach(t.mutations,s=>{const i=new J(s.key,t.batchId);return n=n.delete(i),this.referenceDelegate.markPotentiallyOrphaned(e,s.key)}).next(()=>{this.bo=n})}cs(e){}containsKey(e,t){const n=new J(t,0),s=this.bo.firstAfterOrEqual(n);return p.resolve(t.isEqual(s&&s.key))}performConsistencyCheck(e){return this.mutationQueue.length,p.resolve()}Do(e,t){return this.xo(e)}xo(e){return this.mutationQueue.length===0?0:e-this.mutationQueue[0].batchId}So(e){const t=this.xo(e);return t<0||t>=this.mutationQueue.length?null:this.mutationQueue[t]}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class hf{constructor(e){this.Co=e,this.docs=(function(){return new B(A.comparator)})(),this.size=0}setIndexManager(e){this.indexManager=e}addEntry(e,t){const n=t.key,s=this.docs.get(n),i=s?s.size:0,a=this.Co(t);return this.docs=this.docs.insert(n,{document:t.mutableCopy(),size:a}),this.size+=a-i,this.indexManager.addToCollectionParentIndex(e,n.path.popLast())}removeEntry(e){const t=this.docs.get(e);t&&(this.docs=this.docs.remove(e),this.size-=t.size)}getEntry(e,t){const n=this.docs.get(t);return p.resolve(n?n.document.mutableCopy():ae.newInvalidDocument(t))}getEntries(e,t){let n=he();return t.forEach(s=>{const i=this.docs.get(s);n=n.insert(s,i?i.document.mutableCopy():ae.newInvalidDocument(s))}),p.resolve(n)}getAllEntries(e){let t=he();return this.docs.forEach((n,s)=>{t=t.insert(n,s.document)}),p.resolve(t)}getDocumentsMatchingQuery(e,t,n,s){let i,a;H(t)?(i=U.fromString(Cr(t)),a=l=>kr(t,l)):(i=t.path,a=l=>Ir(t,l));let o=he();const u=new A(i.child("__id-9223372036854775808__")),c=this.docs.getIteratorFrom(u);for(;c.hasNext();){const{key:l,value:{document:h}}=c.getNext();if(!i.isPrefixOf(l.path))break;l.path.length>i.length+1||Zu(Xu(h),n)<=0||(s.has(h.key)||a(h))&&(o=o.insert(h.key,h.mutableCopy()))}return p.resolve(o)}getAllFromCollectionGroup(e,t,n,s){v(9500)}Fo(e,t){return p.forEach(this.docs,n=>t(n))}newChangeBuffer(e){return new ff(this)}getSize(e){return p.resolve(this.size)}}class ff extends rf{constructor(e){super(),this.uo=e}applyChanges(e){const t=[];return this.changes.forEach((n,s)=>{s.isValidDocument()?t.push(this.uo.addEntry(e,s)):this.uo.removeEntry(n)}),p.waitFor(t)}getFromCache(e,t){return this.uo.getEntry(e,t)}getAllFromCache(e,t){return this.uo.getEntries(e,t)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class df{constructor(e){this.persistence=e,this.Oo=new wt(t=>xo(t),So),this.lastRemoteSnapshotVersion=S.min(),this.highestTargetId=0,this.Mo=0,this.No=new Ys,this.targetCount=0,this.Bo=nt.G_()}forEachTarget(e,t){return this.Oo.forEach((n,s)=>t(s)),p.resolve()}getLastRemoteSnapshotVersion(e){return p.resolve(this.lastRemoteSnapshotVersion)}getHighestSequenceNumber(e){return p.resolve(this.Mo)}allocateTargetId(e){return this.highestTargetId=this.Bo.next(),p.resolve(this.highestTargetId)}setTargetsMetadata(e,t,n){return n&&(this.lastRemoteSnapshotVersion=n),t>this.Mo&&(this.Mo=t),p.resolve()}J_(e){this.Oo.set(e.target,e);const t=e.targetId;t>this.highestTargetId&&(this.Bo=new nt(t),this.highestTargetId=t),e.sequenceNumber>this.Mo&&(this.Mo=e.sequenceNumber)}addTargetData(e,t){return this.J_(t),this.targetCount+=1,p.resolve()}updateTargetData(e,t){return this.J_(t),p.resolve()}removeTargetData(e,t){return this.Oo.delete(t.target),this.No.mo(t.targetId),this.targetCount-=1,p.resolve()}removeTargets(e,t,n){let s=0;const i=[];return this.Oo.forEach((a,o)=>{o.sequenceNumber<=t&&n.get(o.targetId)===null&&(this.Oo.delete(a),i.push(this.removeMatchingKeysForTargetId(e,o.targetId)),s++)}),p.waitFor(i).next(()=>s)}getTargetCount(e){return p.resolve(this.targetCount)}getTargetData(e,t){const n=this.Oo.get(t)||null;return p.resolve(n)}addMatchingKeys(e,t,n){return this.No.Ao(t,n),p.resolve()}removeMatchingKeys(e,t,n){this.No.fo(t,n);const s=this.persistence.referenceDelegate,i=[];return s&&t.forEach(a=>{i.push(s.markPotentiallyOrphaned(e,a))}),p.waitFor(i)}removeMatchingKeysForTargetId(e,t){return this.No.mo(t),p.resolve()}getMatchingKeysForTargetId(e,t){const n=this.No.yo(t);return p.resolve(n)}containsKey(e,t){return p.resolve(this.No.containsKey(t))}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Do{constructor(e,t){this.Lo={},this.overlays={},this.$o=new Rr(0),this.Uo=!1,this.Uo=!0,this.ko=new cf,this.referenceDelegate=e(this),this.Qo=new df(this),this.indexManager=new Zh,this.remoteDocumentCache=(function(s){return new hf(s)})(n=>this.referenceDelegate.qo(n)),this.serializer=new Jh(t),this.Ko=new of(this.serializer)}start(){return Promise.resolve()}shutdown(){return this.Uo=!1,Promise.resolve()}get started(){return this.Uo}setDatabaseDeletedListener(){}setNetworkEnabled(){}getIndexManager(e){return this.indexManager}getDocumentOverlayCache(e){let t=this.overlays[e.toKey()];return t||(t=new uf,this.overlays[e.toKey()]=t),t}getMutationQueue(e,t){let n=this.Lo[e.toKey()];return n||(n=new lf(t,this.referenceDelegate),this.Lo[e.toKey()]=n),n}getGlobalsCache(){return this.ko}getTargetCache(){return this.Qo}getRemoteDocumentCache(){return this.remoteDocumentCache}getBundleCache(){return this.Ko}runTransaction(e,t,n){T("MemoryPersistence","Starting transaction:",e);const s=new mf(this.$o.next());return this.referenceDelegate.Wo(),n(s).next(i=>this.referenceDelegate.Go(s).next(()=>i)).toPromise().then(i=>(s.raiseOnCommittedEvent(),i))}jo(e,t){return p.or(Object.values(this.Lo).map(n=>()=>n.containsKey(e,t)))}}class mf extends el{constructor(e){super(),this.currentSequenceNumber=e}}class Js{constructor(e){this.persistence=e,this.zo=new Ys,this.Ho=null}static Jo(e){return new Js(e)}get Yo(){if(this.Ho)return this.Ho;throw v(60996)}addReference(e,t,n){return this.zo.addReference(n,t),this.Yo.delete(n.toString()),p.resolve()}removeReference(e,t,n){return this.zo.removeReference(n,t),this.Yo.add(n.toString()),p.resolve()}markPotentiallyOrphaned(e,t){return this.Yo.add(t.toString()),p.resolve()}removeTarget(e,t){this.zo.mo(t.targetId).forEach(s=>this.Yo.add(s.toString()));const n=this.persistence.getTargetCache();return n.getMatchingKeysForTargetId(e,t.targetId).next(s=>{s.forEach(i=>this.Yo.add(i.toString()))}).next(()=>n.removeTargetData(e,t))}Wo(){this.Ho=new Set}Go(e){const t=this.persistence.getRemoteDocumentCache().newChangeBuffer();return p.forEach(this.Yo,n=>{const s=A.fromPath(n);return this.Zo(e,s).next(i=>{i||t.removeEntry(s,S.min())})}).next(()=>(this.Ho=null,t.apply(e)))}updateLimboDocument(e,t){return this.Zo(e,t).next(n=>{n?this.Yo.delete(t.toString()):this.Yo.add(t.toString())})}qo(e){return 0}Zo(e,t){return p.or([()=>p.resolve(this.zo.containsKey(t)),()=>this.persistence.getTargetCache().containsKey(e,t),()=>this.persistence.jo(e,t)])}}class dr{constructor(e,t){this.persistence=e,this.Xo=new wt(n=>Qh(n.path),(n,s)=>n.isEqual(s)),this.garbageCollector=al(this,t)}static Jo(e,t){return new dr(e,t)}Wo(){}Go(e){return p.resolve()}forEachTarget(e,t){return this.persistence.getTargetCache().forEachTarget(e,t)}Ii(e){const t=this.Z_(e);return this.persistence.getTargetCache().getTargetCount(e).next(n=>t.next(s=>n+s))}Z_(e){let t=0;return this.Ri(e,n=>{t++}).next(()=>t)}Ri(e,t){return p.forEach(this.Xo,(n,s)=>this.eo(e,n,s).next(i=>i?p.resolve():t(s)))}removeTargets(e,t,n){return this.persistence.getTargetCache().removeTargets(e,t,n)}removeOrphanedDocuments(e,t){let n=0;const s=this.persistence.getRemoteDocumentCache(),i=s.newChangeBuffer();return s.Fo(e,a=>this.eo(e,a,t).next(o=>{o||(n++,i.removeEntry(a,S.min()))})).next(()=>i.apply(e)).next(()=>n)}markPotentiallyOrphaned(e,t){return this.Xo.set(t,e.currentSequenceNumber),p.resolve()}removeTarget(e,t){const n=t.withSequenceNumber(e.currentSequenceNumber);return this.persistence.getTargetCache().updateTargetData(e,n)}addReference(e,t,n){return this.Xo.set(n,e.currentSequenceNumber),p.resolve()}removeReference(e,t,n){return this.Xo.set(n,e.currentSequenceNumber),p.resolve()}updateLimboDocument(e,t){return this.Xo.set(t,e.currentSequenceNumber),p.resolve()}qo(e){let t=e.key.toString().length;return e.isFoundDocument()&&(t+=sr(e.data.value)),t}eo(e,t,n){return p.or([()=>this.persistence.jo(e,t),()=>this.persistence.getTargetCache().containsKey(e,t),()=>{const s=this.Xo.get(t);return p.resolve(s!==void 0&&s>n)}])}getCacheSize(e){return this.persistence.getRemoteDocumentCache().getSize(e)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Xs{constructor(e,t,n,s){this.targetId=e,this.fromCache=t,this.Ua=n,this.ka=s}static Qa(e,t){let n=D(),s=D();for(const i of t.docChanges)switch(i.type){case 0:n=n.add(i.doc.key);break;case 1:s=s.add(i.doc.key)}return new Xs(e,t.fromCache,n,s)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function pf(r,e){return A.comparator(r.key,e.key)}/**
 * @license
 * Copyright 2023 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class _f{constructor(){this._documentReadCount=0}get documentReadCount(){return this._documentReadCount}incrementDocumentReadCount(e){this._documentReadCount+=e}}/**
 * @license
 * Copyright 2019 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class gf{constructor(){this.qa=!1,this.Ka=!1,this.Wa=100,this.Ga=(function(){return cu()?8:tl(lu())>0?6:4})()}initialize(e,t){this.ja=e,this.indexManager=t,this.qa=!0}getDocumentsMatchingQuery(e,t,n,s){const i={result:null};return this.za(e,t).next(a=>{i.result=a}).next(()=>{if(!i.result)return this.Ha(e,t,s,n).next(a=>{i.result=a})}).next(()=>{if(i.result)return;const a=new _f;return this.Ja(e,t,a).next(o=>{if(i.result=o,this.Ka)return this.Ya(e,t,a,o.size)})}).next(()=>i.result)}Ya(e,t,n,s){return H(t)?p.resolve():n.documentReadCount<this.Wa?(At()<=Le.DEBUG&&T("QueryEngine","SDK will not create cache indexes for query:",sn(t),"since it only creates cache indexes for collection contains","more than or equal to",this.Wa,"documents"),p.resolve()):(At()<=Le.DEBUG&&T("QueryEngine","Query:",sn(t),"scans",n.documentReadCount,"local documents and returns",s,"documents as results."),n.documentReadCount>this.Ga*s?(At()<=Le.DEBUG&&T("QueryEngine","The SDK decides to create cache indexes for query:",sn(t),"as using cache indexes may help improve performance."),this.indexManager.createTargetIndexes(e,Se(t))):p.resolve())}za(e,t){if(H(t))return p.resolve(null);let n=t;if(bi(n))return p.resolve(null);let s=Se(n);return this.indexManager.getIndexType(e,s).next(i=>i===0?null:(n.limit!==null&&i===1&&(n=Xr(n,null,"F"),s=Se(n)),this.indexManager.getDocumentsMatchingTarget(e,s).next(a=>{const o=D(...a);return this.ja.getDocuments(e,o).next(u=>this.indexManager.getMinOffset(e,s).next(c=>{const l=this.Za(n,u);return this.Xa(n,l,o,c.readTime)?this.za(e,Xr(n,null,"F")):this.eu(e,l,n,c)}))})))}Ha(e,t,n,s){return(H(t)?(function(a){for(const o of a.stages){if(o instanceof Rn||o instanceof Ki)return!1;if(o instanceof Fs){if(o.condition instanceof _o&&o.condition._expr.name==="exists"&&o.condition._expr.params[0]instanceof On&&o.condition._expr.params[0].fieldName===kt)continue;return!1}}return!0})(t):bi(t))||s.isEqual(S.min())?p.resolve(null):this.ja.getDocuments(e,n).next(i=>{const a=this.Za(t,i);return this.Xa(t,a,n,s)?p.resolve(null):(At()<=Le.DEBUG&&T("QueryEngine","Re-using previous result from %s to execute query: %s",s.toString(),ji(t)),this.eu(e,a,t,Ju(s,In)).next(o=>o))})}Za(e,t){let n,s;return H(e)?(n=new G(pf),s=i=>kr(e,i)):(n=new G(Vs(e)),s=i=>Ir(e,i)),t.forEach((i,a)=>{s(a)&&(n=n.add(a))}),n}Xa(e,t,n,s){if(H(e))return(function(o){return o.stages.some(u=>u instanceof Rn||u instanceof Ki)})(e);if(e.limit===null)return!1;if(n.size!==t.size)return!0;const i=e.limitType==="F"?t.last():t.first();return!!i&&(i.hasPendingWrites||i.version.compareTo(s)>0)}Ja(e,t,n){return At()<=Le.DEBUG&&T("QueryEngine","Using full collection scan to execute query:",ji(t)),this.ja.getDocumentsMatchingQuery(e,t,Ze.min(),n)}eu(e,t,n,s){return this.ja.getDocumentsMatchingQuery(e,n,s).next(i=>(t.forEach(a=>{i=i.insert(a.key,a)}),i))}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Zs="LocalStore",yf=3e8;class Ef{constructor(e,t,n,s){this.persistence=e,this.tu=t,this.serializer=s,this.nu=new B(N),this.ru=new wt(i=>xo(i),So),this.iu=new Map,this.su=e.getRemoteDocumentCache(),this.Qo=e.getTargetCache(),this.Ko=e.getBundleCache(),this._u(n)}_u(e){this.documentOverlayCache=this.persistence.getDocumentOverlayCache(e),this.indexManager=this.persistence.getIndexManager(e),this.mutationQueue=this.persistence.getMutationQueue(e,this.indexManager),this.localDocuments=new af(this.su,this.mutationQueue,this.documentOverlayCache,this.indexManager),this.su.setIndexManager(this.indexManager),this.tu.initialize(this.localDocuments,this.indexManager)}collectGarbage(e){return this.persistence.runTransaction("Collect garbage","readwrite-primary",t=>e.collect(t,this.nu))}}function Tf(r,e,t,n){return new Ef(r,e,t,n)}async function ko(r,e){const t=C(r);return await t.persistence.runTransaction("Handle user change","readonly",n=>{let s;return t.mutationQueue.getAllMutationBatches(n).next(i=>(s=i,t._u(e),t.mutationQueue.getAllMutationBatches(n))).next(i=>{const a=[],o=[];let u=D();for(const c of s){a.push(c.batchId);for(const l of c.mutations)u=u.add(l.key)}for(const c of i){o.push(c.batchId);for(const l of c.mutations)u=u.add(l.key)}return t.localDocuments.getDocuments(n,u).next(c=>({ou:c,removedBatchIds:a,addedBatchIds:o}))})})}function wf(r,e){const t=C(r);return t.persistence.runTransaction("Acknowledge batch","readwrite-primary",n=>{const s=e.batch.keys(),i=t.su.newChangeBuffer({trackRemovals:!0});return(function(o,u,c,l){const h=c.batch,d=h.keys();let _=p.resolve();return d.forEach(y=>{_=_.next(()=>l.getEntry(u,y)).next(x=>{const P=c.docVersions.get(y);I(P!==null,48541),x.version.compareTo(P)<0&&(h.applyToRemoteDocument(x,c),x.isValidDocument()&&(x.setReadTime(c.commitVersion),l.addEntry(x)))})}),_.next(()=>o.mutationQueue.removeMutationBatch(u,h))})(t,n,e,i).next(()=>i.apply(n)).next(()=>t.mutationQueue.performConsistencyCheck(n)).next(()=>t.documentOverlayCache.removeOverlaysForBatchId(n,s,e.batch.batchId)).next(()=>t.localDocuments.recalculateAndSaveOverlaysForDocumentKeys(n,(function(o){let u=D();for(let c=0;c<o.mutationResults.length;++c)o.mutationResults[c].transformResults.length>0&&(u=u.add(o.batch.mutations[c].key));return u})(e))).next(()=>t.localDocuments.getDocuments(n,s))})}function Mo(r){const e=C(r);return e.persistence.runTransaction("Get last remote snapshot version","readonly",t=>e.Qo.getLastRemoteSnapshotVersion(t))}function If(r,e){const t=C(r),n=e.snapshotVersion;let s=t.nu;return t.persistence.runTransaction("Apply remote event","readwrite-primary",i=>{const a=t.su.newChangeBuffer({trackRemovals:!0});s=t.nu;const o=[];e.targetChanges.forEach((l,h)=>{const d=s.get(h);if(!d)return;o.push(t.Qo.removeMatchingKeys(i,l.removedDocuments,h).next(()=>t.Qo.addMatchingKeys(i,l.addedDocuments,h)));let _=d.withSequenceNumber(i.currentSequenceNumber);e.targetMismatches.get(h)!==null?_=_.withResumeToken(q.EMPTY_BYTE_STRING,S.min()).withLastLimboFreeSnapshotVersion(S.min()):l.resumeToken.approximateByteSize()>0&&(_=_.withResumeToken(l.resumeToken,n)),s=s.insert(h,_),(function(x,P,k){return x.resumeToken.approximateByteSize()===0||P.snapshotVersion.toMicroseconds()-x.snapshotVersion.toMicroseconds()>=yf?!0:k.addedDocuments.size+k.modifiedDocuments.size+k.removedDocuments.size>0})(d,_,l)&&o.push(t.Qo.updateTargetData(i,_))});let u=he(),c=D();if(e.documentUpdates.forEach(l=>{e.resolvedLimboDocuments.has(l)&&o.push(t.persistence.referenceDelegate.updateLimboDocument(i,l))}),o.push(Vf(i,a,e.documentUpdates).next(l=>{u=l.au,c=l.uu})),!n.isEqual(S.min())){const l=t.Qo.getLastRemoteSnapshotVersion(i).next(h=>t.Qo.setTargetsMetadata(i,i.currentSequenceNumber,n));o.push(l)}return p.waitFor(o).next(()=>a.apply(i)).next(()=>t.localDocuments.getLocalViewOfDocuments(i,u,c)).next(()=>u)}).then(i=>(t.nu=s,i))}function Vf(r,e,t){let n=D(),s=D();return t.forEach(i=>n=n.add(i)),e.getEntries(r,n).next(i=>{let a=he();return t.forEach((o,u)=>{const c=i.get(o);u.isFoundDocument()!==c.isFoundDocument()&&(s=s.add(o)),u.isNoDocument()&&u.version.isEqual(S.min())?(e.removeEntry(o,u.readTime),a=a.insert(o,u)):!c.isValidDocument()||u.version.compareTo(c.version)>0||u.version.compareTo(c.version)===0&&c.hasPendingWrites?(e.addEntry(u),a=a.insert(o,u)):T(Zs,"Ignoring outdated watch update for ",o,". Current version:",c.version," Watch version:",u.version)}),{au:a,uu:s}})}function vf(r,e){const t=C(r);return t.persistence.runTransaction("Get next mutation batch","readonly",n=>(e===void 0&&(e=_s),t.mutationQueue.getNextMutationBatchAfterBatchId(n,e)))}function Af(r,e){const t=C(r);return t.persistence.runTransaction("Allocate target","readwrite",n=>{let s;return t.Qo.getTargetData(n,e).next(i=>i?(s=i,p.resolve(s)):t.Qo.allocateTargetId(n).next(a=>(s=new Fe(e,a,"TargetPurposeListen",n.currentSequenceNumber),t.Qo.addTargetData(n,s).next(()=>s))))}).then(n=>{const s=t.nu.get(n.targetId);return(s===null||n.snapshotVersion.compareTo(s.snapshotVersion)>0)&&(t.nu=t.nu.insert(n.targetId,n),t.ru.set(e,n.targetId)),n})}async function as(r,e,t){const n=C(r),s=n.nu.get(e),i=t?"readwrite":"readwrite-primary";try{t||await n.persistence.runTransaction("Release target",i,a=>n.persistence.referenceDelegate.removeTarget(a,s))}catch(a){if(!zt(a))throw a;T(Zs,`Failed to update sequence numbers for target ${e}: ${a}`)}n.nu=n.nu.remove(e),n.ru.delete(s.target)}function Wi(r,e,t){const n=C(r);let s=S.min(),i=D();return n.persistence.runTransaction("Execute query","readwrite",a=>(function(u,c,l){const h=C(u),d=h.ru.get(l);return d!==void 0?p.resolve(h.nu.get(d)):h.Qo.getTargetData(c,l)})(n,a,H(e)?e:Se(e)).next(o=>{if(o)return s=o.lastLimboFreeSnapshotVersion,n.Qo.getMatchingKeysForTargetId(a,o.targetId).next(u=>{i=u})}).next(()=>n.tu.getDocumentsMatchingQuery(a,e,t?s:S.min(),t?i:D())).next(o=>(Rf(n,o),{documents:o,cu:i})))}function Rf(r,e){e.forEach((t,n)=>{const s=n.key.getCollectionGroup(),i=r.iu.get(s)||S.min();n.readTime.compareTo(i)>0&&r.iu.set(s,n.readTime)})}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Pf{constructor(e,t){this.asyncQueue=e,this.onlineStateHandler=t,this.state="Unknown",this.Iu=0,this.Ru=null,this.Au=!0}Vu(){this.Iu===0&&(this.du("Unknown"),this.Ru=this.asyncQueue.enqueueAfterDelay("online_state_timeout",1e4,()=>(this.Ru=null,this.fu("Backend didn't respond within 10 seconds."),this.du("Offline"),Promise.resolve())))}mu(e){this.state==="Online"?this.du("Unknown"):(this.Iu++,this.Iu>=1&&(this.pu(),this.fu(`Connection failed 1 times. Most recent error: ${e.toString()}`),this.du("Offline")))}set(e){this.pu(),this.Iu=0,e==="Online"&&(this.Au=!1),this.du(e)}du(e){e!==this.state&&(this.state=e,this.onlineStateHandler(e))}fu(e){const t=`Could not reach Cloud Firestore backend. ${e}
This typically indicates that your device does not have a healthy Internet connection at the moment. The client will operate in offline mode until it is able to successfully connect to the backend.`;this.Au?(qe(t),this.Au=!1):T("OnlineStateTracker",t)}pu(){this.Ru!==null&&(this.Ru.cancel(),this.Ru=null)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const Me="RemoteStore";class bf{constructor(e,t,n,s,i){this.localStore=e,this.datastore=t,this.asyncQueue=n,this.remoteSyncer={},this.gu=[],this.yu=new Map,this.wu=new Map,this.bu=new Map,this.Su=new nt(1e3),this.xu=new nt(1001),this.vu=new Set,this.Du=[],this.Cu=i,this.Cu.nn(a=>{n.enqueueAndForget(async()=>{It(this)&&(T(Me,"Restarting streams for network reachability change."),await(async function(u){const c=C(u);c.vu.add(4),await Fn(c),c.Fu.set("Unknown"),c.vu.delete(4),await Mr(c)})(this))})}),this.Fu=new Pf(n,s)}}async function Mr(r){if(It(r))for(const e of r.Du)await e(!0)}async function Fn(r){for(const e of r.Du)await e(!1)}function os(r,e){return r.wu.get(e)||void 0}function Lo(r,e){const t=C(r),n=os(t,e.targetId);if(n!==void 0&&t.yu.has(n))return;const s=(function(o,u){const c=os(o,u);c!==void 0&&o.bu.delete(c);const l=(function(d,_){return _%2!=0?d.xu.next():d.Su.next()})(o,u);return o.wu.set(u,l),o.bu.set(l,u),l})(t,e.targetId);T(Me,"remoteStoreListen mapping SDK target ID to remote",e.targetId,s);const i=new Fe(e.target,s,e.purpose,e.sequenceNumber,e.snapshotVersion,e.lastLimboFreeSnapshotVersion,e.resumeToken);t.yu.set(s,i),ri(t)?ni(t):Wt(t).cr()&&ti(t,i)}function ei(r,e){const t=C(r),n=Wt(t),s=os(t,e);T(Me,"remoteStoreUnlisten removing mapping of SDK target ID to remote",e,s),t.yu.delete(s),t.wu.delete(e),t.bu.delete(s),n.cr()&&Oo(t,s),t.yu.size===0&&(n.cr()?n.hr():It(t)&&t.Fu.set("Unknown"))}function ti(r,e){if(r.Ou.st(e.targetId),e.resumeToken.approximateByteSize()>0||e.snapshotVersion.compareTo(S.min())>0){const t=r.bu.get(e.targetId);if(t===void 0)return void T(Me,"SDK target ID not found for remote ID: "+e.targetId);const n=r.remoteSyncer.getRemoteKeysForTarget(t).size;e=e.withExpectedCount(n)}Wt(r).wr(e)}function Oo(r,e){r.Ou.st(e),Wt(r).br(e)}function ni(r){r.Ou=new _c({getRemoteKeysForTarget:e=>{const t=r.bu.get(e);return t!==void 0?r.remoteSyncer.getRemoteKeysForTarget(t):D()},Nt:e=>r.yu.get(e)||null,vt:()=>r.datastore.serializer.databaseId}),Wt(r).start(),r.Fu.Vu()}function ri(r){return It(r)&&!Wt(r).ur()&&r.yu.size>0}function It(r){return C(r).vu.size===0}function Uo(r){r.Ou=void 0}async function xf(r){r.Fu.set("Online")}async function Sf(r){r.yu.forEach((e,t)=>{ti(r,e)})}async function Cf(r,e){Uo(r),ri(r)?(r.Fu.mu(e),ni(r)):r.Fu.set("Unknown")}async function Nf(r,e,t){if(r.Fu.set("Online"),e instanceof Ga&&e.state===2&&e.cause)try{await(async function(s,i){const a=i.cause;for(const o of i.targetIds){if(s.yu.has(o)){const u=s.bu.get(o);u!==void 0&&(await s.remoteSyncer.rejectListen(u,a),s.wu.delete(u),s.bu.delete(o)),s.yu.delete(o)}s.Ou.removeTarget(o)}})(r,e)}catch(n){T(Me,"Failed to remove targets %s: %s ",e.targetIds.join(","),n),await mr(r,n)}else if(e instanceof Yn?r.Ou.It(e):e instanceof ja?r.Ou.yt(e):r.Ou.Vt(e),!t.isEqual(S.min()))try{const n=await Mo(r.localStore);t.compareTo(n)>=0&&await(function(i,a){const o=i.Ou.Ct(a);o.targetChanges.forEach((c,l)=>{if(c.resumeToken.approximateByteSize()>0){const h=i.yu.get(l);h&&i.yu.set(l,h.withResumeToken(c.resumeToken,a))}}),o.targetMismatches.forEach((c,l)=>{const h=i.yu.get(c);if(!h)return;i.yu.set(c,h.withResumeToken(q.EMPTY_BYTE_STRING,h.snapshotVersion)),Oo(i,c);const d=new Fe(h.target,c,l,h.sequenceNumber);ti(i,d)});const u=(function(l,h){const d=new Map;h.targetChanges.forEach((y,x)=>{const P=l.bu.get(x);P!==void 0&&d.set(P,y)});let _=new B(N);return h.targetMismatches.forEach((y,x)=>{const P=l.bu.get(y);P!==void 0&&(_=_.insert(P,x))}),new Mn(h.snapshotVersion,d,_,h.documentUpdates,h.augmentedDocumentUpdates,h.resolvedLimboDocuments)})(i,o);return i.remoteSyncer.applyRemoteEvent(u)})(r,t)}catch(n){T(Me,"Failed to raise snapshot:",n),await mr(r,n)}}async function mr(r,e,t){if(!zt(e))throw e;r.vu.add(1),await Fn(r),r.Fu.set("Offline"),t||(t=()=>Mo(r.localStore)),r.asyncQueue.enqueueRetryable(async()=>{T(Me,"Retrying IndexedDB access"),await t(),r.vu.delete(1),await Mr(r)})}function Fo(r,e){return e().catch(t=>mr(r,t,e))}async function Lr(r){const e=C(r),t=rt(e);let n=e.gu.length>0?e.gu[e.gu.length-1].batchId:_s;for(;Df(e);)try{const s=await vf(e.localStore,n);if(s===null){e.gu.length===0&&t.hr();break}n=s.batchId,kf(e,s)}catch(s){await mr(e,s)}Bo(e)&&qo(e)}function Df(r){return It(r)&&r.gu.length<10}function kf(r,e){r.gu.push(e);const t=rt(r);t.cr()&&t.Sr&&t.vr(e.mutations)}function Bo(r){return It(r)&&!rt(r).ur()&&r.gu.length>0}function qo(r){rt(r).start()}async function Mf(r){rt(r).Fr()}async function Lf(r){const e=rt(r);for(const t of r.gu)e.vr(t.mutations)}async function Of(r,e,t){const n=r.gu.shift(),s=Hs.from(n,e,t);await Fo(r,()=>r.remoteSyncer.applySuccessfulWrite(s)),await Lr(r)}async function Uf(r,e){e&&rt(r).Sr&&await(async function(n,s){if((function(a){return uc(a)&&a!==g.ABORTED})(s.code)){const i=n.gu.shift();rt(n).Er(),await Fo(n,()=>n.remoteSyncer.rejectFailedWrite(i.batchId,s)),await Lr(n)}})(r,e),Bo(r)&&qo(r)}async function Qi(r,e){const t=C(r);t.asyncQueue.verifyOperationInProgress(),T(Me,"RemoteStore received new credentials");const n=It(t);t.vu.add(3),await Fn(t),n&&t.Fu.set("Unknown"),await t.remoteSyncer.handleCredentialChange(e),t.vu.delete(3),await Mr(t)}async function Ff(r,e){const t=C(r);e?(t.vu.delete(2),await Mr(t)):e||(t.vu.add(2),await Fn(t),t.Fu.set("Unknown"))}function Wt(r){return r.Mu||(r.Mu=(function(t,n,s){const i=C(t);return i.Mr(),new Gc(n,i.connection,i.authCredentials,i.appCheckCredentials,i.serializer,s)})(r.datastore,r.asyncQueue,{gn:xf.bind(null,r),wn:Sf.bind(null,r),Sn:Cf.bind(null,r),yr:Nf.bind(null,r)}),r.Du.push(async e=>{e?(r.Mu.Er(),ri(r)?ni(r):r.Fu.set("Unknown")):(await r.Mu.stop(),Uo(r))})),r.Mu}function rt(r){return r.Nu||(r.Nu=(function(t,n,s){const i=C(t);return i.Mr(),new Wc(n,i.connection,i.authCredentials,i.appCheckCredentials,i.serializer,s)})(r.datastore,r.asyncQueue,{gn:()=>Promise.resolve(),wn:Mf.bind(null,r),Sn:Uf.bind(null,r),Dr:Lf.bind(null,r),Cr:Of.bind(null,r)}),r.Du.push(async e=>{e?(r.Nu.Er(),await Lr(r)):(await r.Nu.stop(),r.gu.length>0&&(T(Me,`Stopping write stream with ${r.gu.length} pending writes`),r.gu=[]))})),r.Nu}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Bf{constructor(e){this.observer=e,this.muted=!1}next(e){this.muted||this.observer.next&&this.Bu(this.observer.next,e)}error(e){this.muted||(this.observer.error?this.Bu(this.observer.error,e):qe("Uncaught Error in snapshot listener:",e.toString()))}Lu(){this.muted=!0}Bu(e,t){setTimeout(()=>{this.muted||e(t)},0)}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class si{constructor(e,t,n,s,i){this.asyncQueue=e,this.timerId=t,this.targetTimeMs=n,this.op=s,this.removalCallback=i,this.deferred=new We,this.then=this.deferred.promise.then.bind(this.deferred.promise),this.deferred.promise.catch(a=>{})}get promise(){return this.deferred.promise}static createAndSchedule(e,t,n,s,i){const a=Date.now()+n,o=new si(e,t,a,s,i);return o.start(n),o}start(e){this.timerHandle=setTimeout(()=>this.handleDelayElapsed(),e)}skipDelay(){return this.handleDelayElapsed()}cancel(e){this.timerHandle!==null&&(this.clearTimeout(),this.deferred.reject(new w(g.CANCELLED,"Operation cancelled"+(e?": "+e:""))))}handleDelayElapsed(){this.asyncQueue.enqueueAndForget(()=>this.timerHandle!==null?(this.clearTimeout(),this.op().then(e=>this.deferred.resolve(e))):Promise.resolve())}clearTimeout(){this.timerHandle!==null&&(this.removalCallback(this),clearTimeout(this.timerHandle),this.timerHandle=null)}}function ii(r,e){if(qe("AsyncQueue",`${e}: ${r}`),zt(r))return new w(g.UNAVAILABLE,`${e}: ${r}`);throw r}class Hi{constructor(){this.activeTargetIds=dc()}rc(e){this.activeTargetIds=this.activeTargetIds.add(e)}sc(e){this.activeTargetIds=this.activeTargetIds.delete(e)}nc(){const e={activeTargetIds:this.activeTargetIds.toArray(),updateTimeMs:Date.now()};return JSON.stringify(e)}}class qf{constructor(){this.Qc=new Hi,this.qc={},this.onlineStateHandler=null,this.sequenceNumberHandler=null}addPendingMutation(e){}updateMutationState(e,t,n){}addLocalQueryTarget(e,t=!0){return t&&this.Qc.rc(e),this.qc[e]||"not-current"}updateQueryState(e,t,n){this.qc[e]=t}removeLocalQueryTarget(e){this.Qc.sc(e)}isLocalQueryTarget(e){return this.Qc.activeTargetIds.has(e)}clearQueryState(e){delete this.qc[e]}getAllActiveQueryTargets(){return this.Qc.activeTargetIds}isActiveQueryTarget(e){return this.Qc.activeTargetIds.has(e)}start(){return this.Qc=new Hi,Promise.resolve()}handleUserChange(e,t,n){}setOnlineState(e){}shutdown(){}writeSequenceNumber(e){}notifyBundleLoaded(e){}}function jr(){return typeof document<"u"?document:null}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class ft{static emptySet(e){return new ft(e.comparator)}constructor(e){this.comparator=e?(t,n)=>e(t,n)||A.comparator(t.key,n.key):(t,n)=>A.comparator(t.key,n.key),this.keyedMap=Pt(),this.sortedSet=new B(this.comparator)}has(e){return this.keyedMap.get(e)!=null}get(e){return this.keyedMap.get(e)}first(){return this.sortedSet.minKey()}last(){return this.sortedSet.maxKey()}isEmpty(){return this.sortedSet.isEmpty()}indexOf(e){const t=this.keyedMap.get(e);return t?this.sortedSet.indexOf(t):-1}get size(){return this.sortedSet.size}forEach(e){this.sortedSet.inorderTraversal((t,n)=>(e(t),!1))}add(e){const t=this.delete(e.key);return t.copy(t.keyedMap.insert(e.key,e),t.sortedSet.insert(e,null))}delete(e){const t=this.get(e);return t?this.copy(this.keyedMap.remove(e),this.sortedSet.remove(t)):this}isEqual(e){if(!(e instanceof ft)||this.size!==e.size)return!1;const t=this.sortedSet.getIterator(),n=e.sortedSet.getIterator();for(;t.hasNext();){const s=t.getNext().key,i=n.getNext().key;if(!s.isEqual(i))return!1}return!0}toString(){const e=[];return this.forEach(t=>{e.push(t.toString())}),e.length===0?"DocumentSet ()":`DocumentSet (
  `+e.join(`  
`)+`
)`}copy(e,t){const n=new ft;return n.comparator=this.comparator,n.keyedMap=e,n.sortedSet=t,n}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Yi{constructor(){this.Kc=new B(A.comparator)}track(e){const t=e.doc.key,n=this.Kc.get(t);n?e.type!==0&&n.type===3?this.Kc=this.Kc.insert(t,e):e.type===3&&n.type!==1?this.Kc=this.Kc.insert(t,{type:n.type,doc:e.doc}):e.type===2&&n.type===2?this.Kc=this.Kc.insert(t,{type:2,doc:e.doc}):e.type===2&&n.type===0?this.Kc=this.Kc.insert(t,{type:0,doc:e.doc}):e.type===1&&n.type===0?this.Kc=this.Kc.remove(t):e.type===1&&n.type===2?this.Kc=this.Kc.insert(t,{type:1,doc:n.doc}):e.type===0&&n.type===1?this.Kc=this.Kc.insert(t,{type:2,doc:e.doc}):v(63341,{Bt:e,Wc:n}):this.Kc=this.Kc.insert(t,e)}Gc(){const e=[];return this.Kc.inorderTraversal((t,n)=>{e.push(n)}),e}}class Bt{constructor(e,t,n,s,i,a,o,u,c){this.query=e,this.docs=t,this.oldDocs=n,this.docChanges=s,this.mutatedKeys=i,this.fromCache=a,this.syncStateChanged=o,this.excludesMetadataChanges=u,this.hasCachedResults=c}static fromInitialDocuments(e,t,n,s,i){const a=[];return t.forEach(o=>{a.push({type:0,doc:o})}),new Bt(e,t,ft.emptySet(t),a,n,s,!0,!1,i)}get hasPendingWrites(){return!this.mutatedKeys.isEmpty()}isEqual(e){if(!(this.fromCache===e.fromCache&&this.hasCachedResults===e.hasCachedResults&&this.syncStateChanged===e.syncStateChanged&&this.mutatedKeys.isEqual(e.mutatedKeys)&&Dr(this.query,e.query)&&this.docs.isEqual(e.docs)&&this.oldDocs.isEqual(e.oldDocs)))return!1;const t=this.docChanges,n=e.docChanges;if(t.length!==n.length)return!1;for(let s=0;s<t.length;s++)if(t[s].type!==n[s].type||!t[s].doc.isEqual(n[s].doc))return!1;return!0}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class $f{constructor(){this.jc=void 0,this.zc=[]}Hc(){return this.zc.some(e=>e.Jc())}}class zf{constructor(){this.queries=Ji(),this.onlineState="Unknown",this.Yc=new Set}terminate(){(function(t,n){const s=C(t),i=s.queries;s.queries=Ji(),i.forEach((a,o)=>{for(const u of o.zc)u.onError(n)})})(this,new w(g.ABORTED,"Firestore shutting down"))}}function Ji(){return new wt(r=>bo(r),Dr)}async function Kf(r,e){const t=C(r);let n=3;const s=e.query;let i=t.queries.get(s);i?!i.Hc()&&e.Jc()&&(n=2):(i=new $f,n=e.Jc()?0:1);try{switch(n){case 0:i.jc=await t.onListen(s,!0);break;case 1:i.jc=await t.onListen(s,!1);break;case 2:await t.onFirstRemoteStoreListen(s)}}catch(a){const o=ii(a,`Initialization of query '${H(e.query)?Be(e.query):sn(e.query)}' failed`);return void e.onError(o)}t.queries.set(s,i),i.zc.push(e),e.Zc(t.onlineState),i.jc&&e.Xc(i.jc)&&ai(t)}async function jf(r,e){const t=C(r),n=e.query;let s=3;const i=t.queries.get(n);if(i){const a=i.zc.indexOf(e);a>=0&&(i.zc.splice(a,1),i.zc.length===0?s=e.Jc()?0:1:!i.Hc()&&e.Jc()&&(s=2))}switch(s){case 0:return t.queries.delete(n),t.onUnlisten(n,!0);case 1:return t.queries.delete(n),t.onUnlisten(n,!1);case 2:return t.onLastRemoteStoreUnlisten(n);default:return}}function Gf(r,e){const t=C(r);let n=!1;for(const s of e){const i=s.query,a=t.queries.get(i);if(a){for(const o of a.zc)o.Xc(s)&&(n=!0);a.jc=s}}n&&ai(t)}function Wf(r,e,t){const n=C(r),s=n.queries.get(e);if(s)for(const i of s.zc)i.onError(t);n.queries.delete(e)}function ai(r){r.Yc.forEach(e=>{e.next()})}var us;(function(r){r.Default="default",r.Cache="cache"})(us||(us={}));class Qf{constructor(e,t,n){this.query=e,this.el=t,this.tl=!1,this.nl=null,this.onlineState="Unknown",this.options=n||{}}Xc(e){if(!this.options.includeMetadataChanges){const n=[];for(const s of e.docChanges)s.type!==3&&n.push(s);e=new Bt(e.query,e.docs,e.oldDocs,n,e.mutatedKeys,e.fromCache,e.syncStateChanged,!0,e.hasCachedResults)}let t=!1;return this.tl?this.rl(e)&&(this.el.next(e),t=!0):this.il(e,this.onlineState)&&(this.sl(e),t=!0),this.nl=e,t}onError(e){this.el.error(e)}Zc(e){this.onlineState=e;let t=!1;return this.nl&&!this.tl&&this.il(this.nl,e)&&(this.sl(this.nl),t=!0),t}il(e,t){if(!e.fromCache||!this.Jc())return!0;const n=t!=="Offline";return(!this.options.waitForSyncWhenOnline||!n)&&(!e.docs.isEmpty()||e.hasCachedResults||t==="Offline")}rl(e){if(e.docChanges.length>0)return!0;const t=this.nl&&this.nl.hasPendingWrites!==e.hasPendingWrites;return!(!e.syncStateChanged&&!t)&&this.options.includeMetadataChanges===!0}sl(e){e=Bt.fromInitialDocuments(e.query,e.docs,e.mutatedKeys,e.fromCache,e.hasCachedResults),this.tl=!0,this.el.next(e)}Jc(){return this.options.source!==us.Cache}}/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class $o{constructor(e){this.key=e}}class zo{constructor(e){this.key=e}}class Hf{constructor(e,t){this.query=e,this.Tl=t,this.Pl=null,this.hasCachedResults=!1,this.current=!1,this.Il=D(),this.mutatedKeys=D(),this.Rl=H(e)?is(e):Vs(e),this.Al=new ft(this.Rl)}get Vl(){return this.Tl}dl(e,t){const n=t?t.fl:new Yi,s=t?t.Al:this.Al;let i=t?t.mutatedKeys:this.mutatedKeys,a=s,o=!1;const[u,c]=this.ml(this.query,s);e.inorderTraversal((h,d)=>{const _=s.get(h),y=tf(this.query,d)?d:null,x=!!_&&this.mutatedKeys.has(_.key),P=!!y&&(y.hasLocalMutations||this.mutatedKeys.has(y.key)&&y.hasCommittedMutations);let k=!1;_&&y?_.data.isEqual(y.data)?x!==P&&(n.track({type:3,doc:y}),k=!0):this.pl(_,y)||(n.track({type:2,doc:y}),k=!0,(u&&this.Rl(y,u)>0||c&&this.Rl(y,c)<0)&&(o=!0)):!_&&y?(n.track({type:0,doc:y}),k=!0):_&&!y&&(n.track({type:1,doc:_}),k=!0,(u||c)&&(o=!0)),k&&(y?(a=a.add(y),i=P?i.add(h):i.delete(h)):(a=a.delete(h),i=i.delete(h)))});const l=this.gl(this.query);if(l)if(H(this.query)){const h=[];a.forEach(y=>h.push(y));const d=No(this.query,h);let _=new ft(is(this.query));for(const y of d)_=_.add(y);a.forEach(y=>{_.has(y.key)||(i=i.delete(y.key),n.track({type:1,doc:y}))}),a=_}else{const h=this.yl(this.query);for(;a.size>l;){const d=h==="F"?a.last():a.first();a=a.delete(d.key),i=i.delete(d.key),n.track({type:1,doc:d})}}return{Al:a,fl:n,Xa:o,mutatedKeys:i}}gl(e){var t;return H(e)?(t=Kr(e))==null?void 0:t.limit:e.limit||void 0}yl(e){if(H(e)){const t=Kr(e);return t&&t.limit<0?"L":"F"}return e.limitType}ml(e,t){var n;if(H(e)){const s=(n=Kr(e))==null?void 0:n.limit;return[t.size===s?t.last():null,null]}return[e.limitType==="F"&&t.size===this.gl(this.query)?t.last():null,e.limitType==="L"&&t.size===this.gl(this.query)?t.first():null]}pl(e,t){return e.hasLocalMutations&&t.hasCommittedMutations&&!t.hasLocalMutations}applyChanges(e,t,n,s){const i=this.Al;this.Al=e.Al,this.mutatedKeys=e.mutatedKeys;const a=e.fl.Gc();a.sort((l,h)=>(function(_,y){const x=P=>{switch(P){case 0:return 1;case 2:case 3:return 2;case 1:return 0;default:return v(20277,{Bt:P})}};return x(_)-x(y)})(l.type,h.type)||this.Rl(l.doc,h.doc)),this.wl(n),s=s??!1;const o=t&&!s?this.bl():[],u=this.Il.size===0&&this.current&&!s?1:0,c=u!==this.Pl;return this.Pl=u,a.length!==0||c?{snapshot:new Bt(this.query,e.Al,i,a,e.mutatedKeys,u===0,c,!1,!!n&&n.resumeToken.approximateByteSize()>0),Sl:o}:{Sl:o}}Zc(e){return this.current&&e==="Offline"?(this.current=!1,this.applyChanges({Al:this.Al,fl:new Yi,mutatedKeys:this.mutatedKeys,Xa:!1},!1)):{Sl:[]}}xl(e){return!this.Tl.has(e)&&!!this.Al.has(e)&&!this.Al.get(e).hasLocalMutations}wl(e){e&&(e.addedDocuments.forEach(t=>this.Tl=this.Tl.add(t)),e.modifiedDocuments.forEach(t=>{}),e.removedDocuments.forEach(t=>this.Tl=this.Tl.delete(t)),this.current=e.current)}bl(){if(!this.current)return[];const e=this.Il;this.Il=D(),this.Al.forEach(n=>{this.xl(n.key)&&(this.Il=this.Il.add(n.key))});const t=[];return e.forEach(n=>{this.Il.has(n)||t.push(new zo(n))}),this.Il.forEach(n=>{e.has(n)||t.push(new $o(n))}),t}vl(e){this.Tl=e.cu,this.Il=D();const t=this.dl(e.documents);return this.applyChanges(t,!0)}Dl(){return Bt.fromInitialDocuments(this.query,this.Al,this.mutatedKeys,this.Pl===0,this.hasCachedResults)}}const oi="SyncEngine";class Yf{constructor(e,t,n){this.query=e,this.targetId=t,this.view=n}}class Jf{constructor(e){this.key=e,this.Cl=!1}}class Xf{constructor(e,t,n,s,i,a){this.localStore=e,this.remoteStore=t,this.eventManager=n,this.sharedClientState=s,this.currentUser=i,this.maxConcurrentLimboResolutions=a,this.Fl={},this.Ol=new wt(o=>bo(o),Dr),this.Ml=new Map,this.Nl=new Set,this.Bl=new B(A.comparator),this.Ll=new Map,this.$l=new Ys,this.Ul={},this.kl=new Map,this.Ql=nt.j_(),this.onlineState="Unknown",this.ql=void 0}get isPrimaryClient(){return this.ql===!0}}async function Zf(r,e,t=!0){const n=Ho(r);let s;const i=n.Ol.get(e);return i?(n.sharedClientState.addLocalQueryTarget(i.targetId),s=i.view.Dl()):s=await Ko(n,e,t,!0),s}async function ed(r,e){const t=Ho(r);await Ko(t,e,!0,!1)}async function Ko(r,e,t,n){const s=await Af(r.localStore,H(e)?e:Se(e)),i=s.targetId,a=r.sharedClientState.addLocalQueryTarget(i,t);let o;return n&&(o=await td(r,e,i,a==="current",s.resumeToken)),r.isPrimaryClient&&t&&Lo(r.remoteStore,s),o}async function td(r,e,t,n,s){r.Kl=(h,d,_)=>(async function(x,P,k,O){let re=P.view.dl(k);re.Xa&&(re=await Wi(x.localStore,P.query,!1).then(({documents:vt})=>P.view.dl(vt,re)));const Ke=O&&O.targetChanges.get(P.targetId),Ae=O&&O.targetMismatches.get(P.targetId)!=null,Vt=P.view.applyChanges(re,x.isPrimaryClient,Ke,Ae);return Zi(x,P.targetId,Vt.Sl),Vt.snapshot})(r,h,d,_);const i=await Wi(r.localStore,e,!0),a=new Hf(e,i.cu),o=a.dl(i.documents),u=Ln.createSynthesizedTargetChangeForCurrentChange(t,n&&r.onlineState!=="Offline",s),c=a.applyChanges(o,r.isPrimaryClient,u);Zi(r,t,c.Sl);const l=new Yf(e,t,a);return r.Ol.set(e,l),r.Ml.has(t)?r.Ml.get(t).push(e):r.Ml.set(t,[e]),c.snapshot}async function nd(r,e,t){const n=C(r),s=n.Ol.get(e),i=n.Ml.get(s.targetId);if(i.length>1)return n.Ml.set(s.targetId,i.filter(a=>!Dr(a,e))),void n.Ol.delete(e);n.isPrimaryClient?(n.sharedClientState.removeLocalQueryTarget(s.targetId),n.sharedClientState.isActiveQueryTarget(s.targetId)||await as(n.localStore,s.targetId,!1).then(()=>{n.sharedClientState.clearQueryState(s.targetId),t&&ei(n.remoteStore,s.targetId),cs(n,s.targetId)}).catch($t)):(cs(n,s.targetId),await as(n.localStore,s.targetId,!0))}async function rd(r,e){const t=C(r),n=t.Ol.get(e),s=t.Ml.get(n.targetId);t.isPrimaryClient&&s.length===1&&(t.sharedClientState.removeLocalQueryTarget(n.targetId),ei(t.remoteStore,n.targetId))}async function sd(r,e,t){const n=hd(r);try{const s=await(function(a,o){const u=C(a),c=L.now(),l=o.reduce((_,y)=>_.add(y.key),D());let h,d;return u.persistence.runTransaction("Locally write mutations","readwrite",_=>{let y=he(),x=D();return u.su.getEntries(_,l).next(P=>{y=P,y.forEach((k,O)=>{O.isValidDocument()||(x=x.add(k))})}).next(()=>u.localDocuments.getOverlayedDocuments(_,y)).next(P=>{h=P;const k=[];for(const O of o){const re=Bu(O,h.get(O.key).overlayedDocument);re!=null&&k.push(new at(O.key,re,va(re.value.mapValue),xe.exists(!0)))}return u.mutationQueue.addMutationBatch(_,c,k,o)}).next(P=>{d=P;const k=P.applyToLocalDocumentSet(h,x);return u.documentOverlayCache.saveOverlays(_,P.batchId,k)})}).then(()=>({batchId:d.batchId,changes:za(h)}))})(n.localStore,e);n.sharedClientState.addPendingMutation(s.batchId),(function(a,o,u){let c=a.Ul[a.currentUser.toKey()];c||(c=new B(N)),c=c.insert(o,u),a.Ul[a.currentUser.toKey()]=c})(n,s.batchId,t),await Bn(n,s.changes),await Lr(n.remoteStore)}catch(s){const i=ii(s,"Failed to persist write");t.reject(i)}}async function jo(r,e){const t=C(r);try{const n=await If(t.localStore,e);e.targetChanges.forEach((s,i)=>{const a=t.Ll.get(i);a&&(I(s.addedDocuments.size+s.modifiedDocuments.size+s.removedDocuments.size<=1,22616),s.addedDocuments.size>0?a.Cl=!0:s.modifiedDocuments.size>0?I(a.Cl,14607):s.removedDocuments.size>0&&(I(a.Cl,42227),a.Cl=!1))}),await Bn(t,n,e)}catch(n){await $t(n)}}function Xi(r,e,t){const n=C(r);if(n.isPrimaryClient&&t===0||!n.isPrimaryClient&&t===1){const s=[];n.Ol.forEach((i,a)=>{const o=a.view.Zc(e);o.snapshot&&s.push(o.snapshot)}),(function(a,o){const u=C(a);u.onlineState=o;let c=!1;u.queries.forEach((l,h)=>{for(const d of h.zc)d.Zc(o)&&(c=!0)}),c&&ai(u)})(n.eventManager,e),s.length&&n.Fl.yr(s),n.onlineState=e,n.isPrimaryClient&&n.sharedClientState.setOnlineState(e)}}async function id(r,e,t){const n=C(r);n.sharedClientState.updateQueryState(e,"rejected",t);const s=n.Ll.get(e),i=s&&s.key;if(i){let a=new B(A.comparator);a=a.insert(i,ae.newNoDocument(i,S.min()));const o=D().add(i),u=new Mn(S.min(),new Map,new B(N),a,he(),o);await jo(n,u),n.Bl=n.Bl.remove(i),n.Ll.delete(e),ui(n)}else await as(n.localStore,e,!1).then(()=>cs(n,e,t)).catch($t)}async function ad(r,e){const t=C(r),n=e.batch.batchId;try{const s=await wf(t.localStore,e);Wo(t,n,null),Go(t,n),t.sharedClientState.updateMutationState(n,"acknowledged"),await Bn(t,s)}catch(s){await $t(s)}}async function od(r,e,t){const n=C(r);try{const s=await(function(a,o){const u=C(a);return u.persistence.runTransaction("Reject batch","readwrite-primary",c=>{let l;return u.mutationQueue.lookupMutationBatch(c,o).next(h=>(I(h!==null,37113),l=h.keys(),u.mutationQueue.removeMutationBatch(c,h))).next(()=>u.mutationQueue.performConsistencyCheck(c)).next(()=>u.documentOverlayCache.removeOverlaysForBatchId(c,l,o)).next(()=>u.localDocuments.recalculateAndSaveOverlaysForDocumentKeys(c,l)).next(()=>u.localDocuments.getDocuments(c,l))})})(n.localStore,e);Wo(n,e,t),Go(n,e),n.sharedClientState.updateMutationState(e,"rejected",t),await Bn(n,s)}catch(s){await $t(s)}}function Go(r,e){(r.kl.get(e)||[]).forEach(t=>{t.resolve()}),r.kl.delete(e)}function Wo(r,e,t){const n=C(r);let s=n.Ul[n.currentUser.toKey()];if(s){const i=s.get(e);i&&(t?i.reject(t):i.resolve(),s=s.remove(e)),n.Ul[n.currentUser.toKey()]=s}}function cs(r,e,t=null){r.sharedClientState.removeLocalQueryTarget(e);for(const n of r.Ml.get(e))r.Ol.delete(n),t&&r.Fl.Wl(n,t);r.Ml.delete(e),r.isPrimaryClient&&r.$l.mo(e).forEach(n=>{r.$l.containsKey(n)||Qo(r,n)})}function Qo(r,e){r.Nl.delete(e.path.canonicalString());const t=r.Bl.get(e);t!==null&&(ei(r.remoteStore,t),r.Bl=r.Bl.remove(e),r.Ll.delete(t),ui(r))}function Zi(r,e,t){for(const n of t)n instanceof $o?(r.$l.addReference(n.key,e),ud(r,n)):n instanceof zo?(T(oi,"Document no longer in limbo: "+n.key),r.$l.removeReference(n.key,e),r.$l.containsKey(n.key)||Qo(r,n.key)):v(19791,{Gl:n})}function ud(r,e){const t=e.key,n=t.path.canonicalString();r.Bl.get(t)||r.Nl.has(n)||(T(oi,"New document in limbo: "+t),r.Nl.add(n),ui(r))}function ui(r){for(;r.Nl.size>0&&r.Bl.size<r.maxConcurrentLimboResolutions;){const e=r.Nl.values().next().value;r.Nl.delete(e);const t=new A(U.fromString(e)),n=r.Ql.next();r.Ll.set(n,new Jf(t)),r.Bl=r.Bl.insert(t,n),Lo(r.remoteStore,new Fe(Se(Is(t.path)),n,"TargetPurposeLimboResolution",Rr.Lr))}}async function Bn(r,e,t){const n=C(r),s=[],i=[],a=[];n.Ol.isEmpty()||(n.Ol.forEach((o,u)=>{a.push(n.Kl(u,e,t).then(c=>{var l;if((c||t)&&n.isPrimaryClient){const h=c?!c.fromCache:(l=t==null?void 0:t.targetChanges.get(u.targetId))==null?void 0:l.current;n.sharedClientState.updateQueryState(u.targetId,h?"current":"not-current")}if(c){s.push(c);const h=Xs.Qa(u.targetId,c);i.push(h)}}))}),await Promise.all(a),n.Fl.yr(s),await(async function(u,c){const l=C(u);try{await l.persistence.runTransaction("notifyLocalViewChanges","readwrite",h=>p.forEach(c,d=>p.forEach(d.Ua,_=>l.persistence.referenceDelegate.addReference(h,d.targetId,_)).next(()=>p.forEach(d.ka,_=>l.persistence.referenceDelegate.removeReference(h,d.targetId,_)))))}catch(h){if(!zt(h))throw h;T(Zs,"Failed to update sequence numbers: "+h)}for(const h of c){const d=h.targetId;if(!h.fromCache){const _=l.nu.get(d),y=_.snapshotVersion,x=_.withLastLimboFreeSnapshotVersion(y);l.nu=l.nu.insert(d,x)}}})(n.localStore,i))}async function cd(r,e){const t=C(r);if(!t.currentUser.isEqual(e)){T(oi,"User change. New user:",e.toKey());const n=await ko(t.localStore,e);t.currentUser=e,(function(i,a){i.kl.forEach(o=>{o.forEach(u=>{u.reject(new w(g.CANCELLED,a))})}),i.kl.clear()})(t,"'waitForPendingWrites' promise is rejected due to a user change."),t.sharedClientState.handleUserChange(e,n.removedBatchIds,n.addedBatchIds),await Bn(t,n.ou)}}function ld(r,e){const t=C(r),n=t.Ll.get(e);if(n&&n.Cl)return D().add(n.key);{let s=D();const i=t.Ml.get(e);if(!i)return s;for(const a of i??[]){const o=t.Ol.get(a);s=s.unionWith(o.view.Vl)}return s}}function Ho(r){const e=C(r);return e.remoteStore.remoteSyncer.applyRemoteEvent=jo.bind(null,e),e.remoteStore.remoteSyncer.getRemoteKeysForTarget=ld.bind(null,e),e.remoteStore.remoteSyncer.rejectListen=id.bind(null,e),e.Fl.yr=Gf.bind(null,e.eventManager),e.Fl.Wl=Wf.bind(null,e.eventManager),e}function hd(r){const e=C(r);return e.remoteStore.remoteSyncer.applySuccessfulWrite=ad.bind(null,e),e.remoteStore.remoteSyncer.rejectFailedWrite=od.bind(null,e),e}class pr{constructor(){this.kind="memory",this.synchronizeTabs=!1}async initialize(e){this.serializer=Vr(e.databaseInfo.databaseId),this.sharedClientState=this.zl(e),this.persistence=this.Hl(e),await this.persistence.start(),this.localStore=this.Jl(e),this.gcScheduler=this.Yl(e,this.localStore),this.indexBackfillerScheduler=this.Zl(e,this.localStore)}Yl(e,t){return null}Zl(e,t){return null}Jl(e){return Tf(this.persistence,new gf,e.initialUser,this.serializer)}Hl(e){return new Do(Js.Jo,this.serializer)}zl(e){return new qf}async terminate(){var e,t;(e=this.gcScheduler)==null||e.stop(),(t=this.indexBackfillerScheduler)==null||t.stop(),this.sharedClientState.shutdown(),await this.persistence.shutdown()}}pr.provider={build:()=>new pr};class fd extends pr{constructor(e){super(),this.cacheSizeBytes=e}Yl(e,t){I(this.persistence.referenceDelegate instanceof dr,46915);const n=this.persistence.referenceDelegate.garbageCollector;return new sl(n,e.asyncQueue,t)}Hl(e){const t=this.cacheSizeBytes!==void 0?ce.withCacheSize(this.cacheSizeBytes):ce.DEFAULT;return new Do(n=>dr.Jo(n,t),this.serializer)}}class ls{async initialize(e,t){this.localStore||(this.localStore=e.localStore,this.sharedClientState=e.sharedClientState,this.datastore=this.createDatastore(t),this.remoteStore=this.createRemoteStore(t),this.eventManager=this.createEventManager(t),this.syncEngine=this.createSyncEngine(t,!e.synchronizeTabs),this.sharedClientState.onlineStateHandler=n=>Xi(this.syncEngine,n,1),this.remoteStore.remoteSyncer.handleCredentialChange=cd.bind(null,this.syncEngine),await Ff(this.remoteStore,this.syncEngine.isPrimaryClient))}createEventManager(e){return(function(){return new zf})()}createDatastore(e){const t=Vr(e.databaseInfo.databaseId),n=jc(e.databaseInfo);return Yc(e.authCredentials,e.appCheckCredentials,n,t)}createRemoteStore(e){return(function(n,s,i,a,o){return new bf(n,s,i,a,o)})(this.localStore,this.datastore,e.asyncQueue,t=>Xi(this.syncEngine,t,0),(function(){return Li.En()?new Li:new qc})())}createSyncEngine(e,t){return(function(s,i,a,o,u,c,l){const h=new Xf(s,i,a,o,u,c);return l&&(h.ql=!0),h})(this.localStore,this.remoteStore,this.eventManager,this.sharedClientState,e.initialUser,e.maxConcurrentLimboResolutions,t)}async terminate(){var e,t;await(async function(s){const i=C(s);T(Me,"RemoteStore shutting down."),i.vu.add(5),await Fn(i),i.Cu.shutdown(),i.Fu.set("Unknown")})(this.remoteStore),(e=this.datastore)==null||e.terminate(),(t=this.eventManager)==null||t.terminate()}}ls.provider={build:()=>new ls};/**
 * @license
 * Copyright 2017 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const st="FirestoreClient";class dd{constructor(e,t,n,s,i){this.authCredentials=e,this.appCheckCredentials=t,this.asyncQueue=n,this._databaseInfo=s,this.user=ie.UNAUTHENTICATED,this.clientId=ds.newId(),this.authCredentialListener=()=>Promise.resolve(),this.appCheckCredentialListener=()=>Promise.resolve(),this._uninitializedComponentsProvider=i,this.authCredentials.start(n,async a=>{T(st,"Received user=",a.uid),await this.authCredentialListener(a),this.user=a}),this.appCheckCredentials.start(n,a=>(T(st,"Received new app check token=",a),this.appCheckCredentialListener(a,this.user)))}get configuration(){return{asyncQueue:this.asyncQueue,databaseInfo:this._databaseInfo,clientId:this.clientId,authCredentials:this.authCredentials,appCheckCredentials:this.appCheckCredentials,initialUser:this.user,maxConcurrentLimboResolutions:100}}setCredentialChangeListener(e){this.authCredentialListener=e}setAppCheckTokenChangeListener(e){this.appCheckCredentialListener=e}terminate(){this.asyncQueue.enterRestrictedMode();const e=new We;return this.asyncQueue.enqueueAndForgetEvenWhileRestricted(async()=>{try{this._onlineComponents&&await this._onlineComponents.terminate(),this._offlineComponents&&await this._offlineComponents.terminate(),this.authCredentials.shutdown(),this.appCheckCredentials.shutdown(),e.resolve()}catch(t){const n=ii(t,"Failed to shutdown persistence");e.reject(n)}}),e.promise}}async function Gr(r,e){r.asyncQueue.verifyOperationInProgress(),T(st,"Initializing OfflineComponentProvider");const t=r.configuration;await e.initialize(t);let n=t.initialUser;r.setCredentialChangeListener(async s=>{n.isEqual(s)||(await ko(e.localStore,s),n=s)}),e.persistence.setDatabaseDeletedListener(()=>r.terminate()),r._offlineComponents=e}async function ea(r,e){r.asyncQueue.verifyOperationInProgress();const t=await md(r);T(st,"Initializing OnlineComponentProvider"),await e.initialize(t,r.configuration),r.setCredentialChangeListener(n=>Qi(e.remoteStore,n)),r.setAppCheckTokenChangeListener((n,s)=>Qi(e.remoteStore,s)),r._onlineComponents=e}async function md(r){if(!r._offlineComponents)if(r._uninitializedComponentsProvider){T(st,"Using user provided OfflineComponentProvider");try{await Gr(r,r._uninitializedComponentsProvider._offline)}catch(e){const t=e;if(!(function(s){return s.name==="FirebaseError"?s.code===g.FAILED_PRECONDITION||s.code===g.UNIMPLEMENTED:!(typeof DOMException<"u"&&s instanceof DOMException)||s.code===22||s.code===20||s.code===11})(t))throw t;ve("Error using user provided cache. Falling back to memory cache: "+t),await Gr(r,new pr)}}else T(st,"Using default OfflineComponentProvider"),await Gr(r,new fd(void 0));return r._offlineComponents}async function Yo(r){return r._onlineComponents||(r._uninitializedComponentsProvider?(T(st,"Using user provided OnlineComponentProvider"),await ea(r,r._uninitializedComponentsProvider._online)):(T(st,"Using default OnlineComponentProvider"),await ea(r,new ls))),r._onlineComponents}function pd(r){return Yo(r).then(e=>e.syncEngine)}async function _d(r){const e=await Yo(r),t=e.eventManager;return t.onListen=Zf.bind(null,e.syncEngine),t.onUnlisten=nd.bind(null,e.syncEngine),t.onFirstRemoteStoreListen=ed.bind(null,e.syncEngine),t.onLastRemoteStoreUnlisten=rd.bind(null,e.syncEngine),t}function gd(r,e,t={}){const n=new We;return r.asyncQueue.enqueueAndForget(async()=>(function(i,a,o,u,c){const l=new Bf({next:d=>{l.Lu(),a.enqueueAndForget(()=>jf(i,h));const _=d.docs.has(o);!_&&d.fromCache?c.reject(new w(g.UNAVAILABLE,"Failed to get document because the client is offline.")):_&&d.fromCache&&u&&u.source==="server"?c.reject(new w(g.UNAVAILABLE,'Failed to get document from server. (However, this document does exist in the local cache. Run again without setting source to "server" to retrieve the cached document.)')):c.resolve(d)},error:d=>c.reject(d)}),h=new Qf(Is(o.path),l,{includeMetadataChanges:!0,waitForSyncWhenOnline:!0});return Kf(i,h)})(await _d(r),r.asyncQueue,e,t,n)),n.promise}function yd(r,e){const t=new We;return r.asyncQueue.enqueueAndForget(async()=>sd(await pd(r),e,t)),t.promise}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */let Jo=class{constructor(e,t,n,s,i){this._firestore=e,this._userDataWriter=t,this._key=n,this._document=s,this._converter=i}get id(){return this._key.path.lastSegment()}get ref(){return new j(this._firestore,this._converter,this._key)}exists(){return this._document!==null}data(){if(this._document){if(this._converter){const e=new Ed(this._firestore,this._userDataWriter,this._key,this._document,null);return this._converter.fromFirestore(e)}return this._userDataWriter.convertValue(this._document.data.value)}}_fieldsProto(){var e;return((e=this._document)==null?void 0:e.data.clone().value.mapValue.fields)??void 0}get(e){if(this._document){const t=this._document.data.field(Ft("DocumentSnapshot.get",e));if(t!==null)return this._userDataWriter.convertValue(t)}}},Ed=class extends Jo{data(){return super.data()}};/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Td{convertValue(e,t="none"){switch(W(e)){case 0:return null;case 2:return e.booleanValue;case 3:if("mapValue"in e){if(Xe(e))return this.convertToInt32Value(e.mapValue);if(Ve(e))return this.convertToDecimal128Value(e.mapValue)}return $(e.integerValue||e.doubleValue);case 4:return this.convertTimestamp(e.timestampValue);case 6:return this.convertServerTimestamp(e,t);case 7:return e.stringValue;case 8:return"bytesValue"in e?this.convertBytes(yt(e.bytesValue)):this.convertToBytesWithSubtype(e.mapValue);case 9:return this.convertReference(e.referenceValue);case 11:return this.convertGeoPoint(e.geoPointValue);case 13:return this.convertArray(e.arrayValue,t);case 15:return this.convertObject(e.mapValue,t);case 14:return this.convertVectorValue(e.mapValue);case 12:return this.convertToRegexValue(e.mapValue);case 10:return this.convertToBsonObjectId(e.mapValue);case 5:return this.convertToBsonTimestamp(e.mapValue);case 16:return Oe.instance();case 1:return Ue.instance();default:throw v(62114,{value:e})}}convertObject(e,t){return this.convertObjectMap(e.fields,t)}convertObjectMap(e,t="none"){const n={};return it(e,(s,i)=>{n[s]=this.convertValue(i,t)}),n}convertVectorValue(e){var n,s,i;const t=(i=(s=(n=e.fields)==null?void 0:n[dn].arrayValue)==null?void 0:s.values)==null?void 0:i.map(a=>$(a.doubleValue));return new fe(t)}convertToBsonObjectId(e){var n,s;const t=((s=(n=e.fields)==null?void 0:n[mn])==null?void 0:s.stringValue)??"";return new Ps(t)}convertToBytesWithSubtype(e){var o;const t=(o=e.fields)==null?void 0:o[gr],n=t==null?void 0:t.bytesValue;if(!n)throw new Error("Received incorrect bytesValue for Bytes with subtype");const s=yt(n).toUint8Array();if(s.length===0)throw new Error("Received empty bytesValue for Bytes with subtype");const i=s[0],a=s.slice(1);return new _e(q.fromUint8Array(a),i)}convertToBsonTimestamp(e){var i,a,o,u,c,l,h;const t=(i=e.fields)==null?void 0:i[ct],n=Number((u=(o=(a=t==null?void 0:t.mapValue)==null?void 0:a.fields)==null?void 0:o[nr])==null?void 0:u.integerValue),s=Number((h=(l=(c=t==null?void 0:t.mapValue)==null?void 0:c.fields)==null?void 0:l[rr])==null?void 0:h.integerValue);return new bs(n,s)}convertToRegexValue(e){var s,i,a,o,u,c,l,h,d,_;const t=((u=(o=(a=(i=(s=e.fields)==null?void 0:s[Ge])==null?void 0:i.mapValue)==null?void 0:a.fields)==null?void 0:o[er])==null?void 0:u.stringValue)??"",n=((_=(d=(h=(l=(c=e.fields)==null?void 0:c[Ge])==null?void 0:l.mapValue)==null?void 0:h.fields)==null?void 0:d[tr])==null?void 0:_.stringValue)??"";return new Ds(t,n)}convertToInt32Value(e){var n,s;const t=Number((s=(n=e.fields)==null?void 0:n[Tt])==null?void 0:s.integerValue);return new Ss(t)}convertToDecimal128Value(e){var n,s;const t=((s=(n=e.fields)==null?void 0:n[Je])==null?void 0:s.stringValue)??"";return new xs(t)}convertGeoPoint(e){return new Ne($(e.latitude),$(e.longitude))}convertArray(e,t){return(e.values||[]).map(n=>this.convertValue(n,t))}convertServerTimestamp(e,t){switch(t){case"previous":const n=Dn(e);return n==null?null:this.convertValue(n,t);case"estimate":return this.convertTimestamp(Mt(e));default:return null}}convertTimestamp(e){const t=Ye(e);return new L(t.seconds,t.nanos)}convertDocumentKey(e,t){const n=U.fromString(e);I(Xa(n),9688,{name:e});const s=new hn(n.get(1),n.get(3)),i=new A(n.popFirst(5));return s.isEqual(t)||qe(`A document reference to ${i} refers to a different database (${s.projectId}/${s.database}), which is not supported. It will be treated as a reference in the current database (${t.projectId}/${t.database}) instead.`),i}}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function wd(r,e,t){let n;return n=r?r.toFirestore(e):e,n}/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */const ta="AsyncQueue";class na{constructor(e=Promise.resolve()){this.oE=[],this.aE=!1,this.uE=[],this.cE=null,this.lE=!1,this.EE=!1,this.hE=[],this.ar=new no(this,"async_queue_retry"),this.TE=()=>{const n=jr();n&&T(ta,"Visibility state changed to "+n.visibilityState),this.ar.er()},this.PE=e;const t=jr();t&&typeof t.addEventListener=="function"&&t.addEventListener("visibilitychange",this.TE)}get isShuttingDown(){return this.aE}enqueueAndForget(e){this.enqueue(e)}enqueueAndForgetEvenWhileRestricted(e){this.IE(),this.RE(e)}enterRestrictedMode(e){if(!this.aE){this.aE=!0,this.EE=e||!1;const t=jr();t&&typeof t.removeEventListener=="function"&&t.removeEventListener("visibilitychange",this.TE)}}enqueue(e){if(this.IE(),this.aE)return new Promise(()=>{});const t=new We;return this.RE(()=>this.aE&&this.EE?Promise.resolve():(e().then(t.resolve,t.reject),t.promise)).then(()=>t.promise)}enqueueRetryable(e){this.enqueueAndForget(()=>(this.oE.push(e),this.AE()))}async AE(){if(this.oE.length!==0){try{await this.oE[0](),this.oE.shift(),this.ar.reset()}catch(e){if(!zt(e))throw e;T(ta,"Operation failed with retryable error: "+e)}this.oE.length>0&&this.ar.Zn(()=>this.AE())}}RE(e){const t=this.PE.then(()=>(this.lE=!0,e().catch(n=>{throw this.cE=n,this.lE=!1,qe("INTERNAL UNHANDLED ERROR: ",ra(n)),n}).then(n=>(this.lE=!1,n))));return this.PE=t,t}enqueueAfterDelay(e,t,n){this.IE(),this.hE.indexOf(e)>-1&&(t=0);const s=si.createAndSchedule(this,e,t,n,i=>this.VE(i));return this.uE.push(s),s}IE(){this.cE&&v(47125,{dE:ra(this.cE)})}verifyOperationInProgress(){}async fE(){let e;do e=this.PE,await e;while(e!==this.PE)}mE(e){for(const t of this.uE)if(t.timerId===e)return!0;return!1}pE(e){return this.fE().then(()=>{this.uE.sort((t,n)=>t.targetTimeMs-n.targetTimeMs);for(const t of this.uE)if(t.skipDelay(),e!=="all"&&t.timerId===e)break;return this.fE()})}gE(e){this.hE.push(e)}VE(e){const t=this.uE.indexOf(e);this.uE.splice(t,1)}}function ra(r){let e=r.message||"";return r.stack&&(e=r.stack.includes(r.message)?r.stack:r.message+`
`+r.stack),e}class Or extends Cs{constructor(e,t,n,s){super(e,t,n,s),this.type="firestore",this._queue=new na,this._persistenceKey=(s==null?void 0:s.name)||"[DEFAULT]"}async _terminate(){if(this._firestoreClient){const e=this._firestoreClient.terminate();this._queue=new na(e),this._firestoreClient=void 0,await e}}}function kd(r,e){const t=typeof r=="object"?r:ru(),n=typeof r=="string"?r:e||Zn,s=su(t,"firestore").getImmediate({identifier:n});if(!s._initialized){const i=iu("firestore");i&&ol(s,...i)}return s}function Xo(r){if(r._terminated)throw new w(g.FAILED_PRECONDITION,"The client has already been terminated.");return r._firestoreClient||Id(r),r._firestoreClient}function Id(r){var n,s,i,a;const e=r._freezeSettings(),t=Xc(r._databaseId,((n=r._app)==null?void 0:n.options.appId)||"",r._persistenceKey,(s=r._app)==null?void 0:s.options.apiKey,e);r._componentsProvider||(i=e.localCache)!=null&&i._offlineComponentProvider&&((a=e.localCache)!=null&&a._onlineComponentProvider)&&(r._componentsProvider={_offline:e.localCache._offlineComponentProvider,_online:e.localCache._onlineComponentProvider}),r._firestoreClient=new dd(r._authCredentials,r._appCheckCredentials,r._queue,t,r._componentsProvider&&(function(u){const c=u==null?void 0:u._online.build();return{_offline:u==null?void 0:u._offline.build(c),_online:c}})(r._componentsProvider))}/**
 * @license
 * Copyright 2024 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */class Vd extends Td{constructor(e){super(),this.firestore=e}convertBytes(e){return new _e(e)}convertReference(e){const t=this.convertDocumentKey(e,this.firestore._databaseId);return new j(this.firestore,null,t)}}class en{constructor(e,t){this.hasPendingWrites=e,this.fromCache=t}isEqual(e){return this.hasPendingWrites===e.hasPendingWrites&&this.fromCache===e.fromCache}}class dt extends Jo{constructor(e,t,n,s,i,a){super(e,t,n,s,a),this._firestore=e,this._firestoreImpl=e,this.metadata=i}exists(){return super.exists()}data(e={}){if(this._document){if(this._converter){const t=new Xn(this._firestore,this._userDataWriter,this._key,this._document,this.metadata,null);return this._converter.fromFirestore(t,e)}return this._userDataWriter.convertValue(this._document.data.value,e.serverTimestamps)}}get(e,t={}){if(this._document){const n=this._document.data.field(Ft("DocumentSnapshot.get",e));if(n!==null)return this._userDataWriter.convertValue(n,t.serverTimestamps)}}toJSON(){if(this.metadata.hasPendingWrites)throw new w(g.FAILED_PRECONDITION,"DocumentSnapshot.toJSON() attempted to serialize a document with pending writes. Await waitForPendingWrites() before invoking toJSON().");const e=this._document,t={};return t.type=dt._jsonSchemaVersion,t.bundle="",t.bundleSource="DocumentSnapshot",t.bundleName=this._key.toString(),!e||!e.isValidDocument()||!e.isFoundDocument()?t:(this._userDataWriter.convertObjectMap(e.data.value.mapValue.fields,"previous"),t.bundle=(this._firestore,this.ref.path,"NOT SUPPORTED"),t)}}dt._jsonSchemaVersion="firestore/documentSnapshot/1.0",dt._jsonSchema={type:z("string",dt._jsonSchemaVersion),bundleSource:z("string","DocumentSnapshot"),bundleName:z("string"),bundle:z("string")};class Xn extends dt{data(e={}){return super.data(e)}}class cn{constructor(e,t,n,s){this._firestore=e,this._userDataWriter=t,this._snapshot=s,this.metadata=new en(s.hasPendingWrites,s.fromCache),this.query=n}get docs(){const e=[];return this.forEach(t=>e.push(t)),e}get size(){return this._snapshot.docs.size}get empty(){return this.size===0}forEach(e,t){this._snapshot.docs.forEach(n=>{e.call(t,new Xn(this._firestore,this._userDataWriter,n.key,n,new en(this._snapshot.mutatedKeys.has(n.key),this._snapshot.fromCache),this.query.converter))})}docChanges(e={}){const t=!!e.includeMetadataChanges;if(t&&this._snapshot.excludesMetadataChanges)throw new w(g.INVALID_ARGUMENT,"To include metadata changes with your document changes, you must also pass { includeMetadataChanges:true } to onSnapshot().");return this._cachedChanges&&this._cachedChangesIncludeMetadataChanges===t||(this._cachedChanges=(function(s,i){if(s._snapshot.oldDocs.isEmpty()){let a=0;return s._snapshot.docChanges.map(o=>{H(s._snapshot.query)?is(s._snapshot.query):Vs(s.query._query);const u=new Xn(s._firestore,s._userDataWriter,o.doc.key,o.doc,new en(s._snapshot.mutatedKeys.has(o.doc.key),s._snapshot.fromCache),s.query.converter);return o.doc,{type:"added",doc:u,oldIndex:-1,newIndex:a++}})}{let a=s._snapshot.oldDocs;return s._snapshot.docChanges.filter(o=>i||o.type!==3).map(o=>{const u=new Xn(s._firestore,s._userDataWriter,o.doc.key,o.doc,new en(s._snapshot.mutatedKeys.has(o.doc.key),s._snapshot.fromCache),s.query.converter);let c=-1,l=-1;return o.type!==0&&(c=a.indexOf(o.doc.key),a=a.delete(o.doc.key)),o.type!==1&&(a=a.add(o.doc),l=a.indexOf(o.doc.key)),{type:vd(o.type),doc:u,oldIndex:c,newIndex:l}})}})(this,t),this._cachedChangesIncludeMetadataChanges=t),this._cachedChanges}toJSON(){if(this.metadata.hasPendingWrites)throw new w(g.FAILED_PRECONDITION,"QuerySnapshot.toJSON() attempted to serialize a document with pending writes. Await waitForPendingWrites() before invoking toJSON().");const e={};e.type=cn._jsonSchemaVersion,e.bundleSource="QuerySnapshot",e.bundleName=ds.newId(),this._firestore._databaseId.database,this._firestore._databaseId.projectId;const t=[],n=[],s=[];return this.docs.forEach(i=>{i._document!==null&&(t.push(i._document),n.push(this._userDataWriter.convertObjectMap(i._document.data.value.mapValue.fields,"previous")),s.push(i.ref.path))}),e.bundle=(this._firestore,this.query._query,e.bundleName,"NOT SUPPORTED"),e}}function vd(r){switch(r){case 0:return"added";case 2:case 3:return"modified";case 1:return"removed";default:return v(61501,{type:r})}}/**
 * @license
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */cn._jsonSchemaVersion="firestore/querySnapshot/1.0",cn._jsonSchema={type:z("string",cn._jsonSchemaVersion),bundleSource:z("string","QuerySnapshot"),bundleName:z("string"),bundle:z("string")};/**
 * @license
 * Copyright 2020 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */function Md(r){r=gt(r,j);const e=gt(r.firestore,Or),t=Xo(e);return gd(t,r._key).then(n=>Ad(e,r,n))}function Ld(r,e,t){r=gt(r,j);const n=gt(r.firestore,Or),s=wd(r.converter,e),i=uo(n);return Zo(n,[hl(i,"setDoc",r._key,s,r.converter!==null,t).toMutation(r._key,xe.none())])}function Od(r,e,t,...n){r=gt(r,j);const s=gt(r.firestore,Or),i=uo(s);let a;return a=typeof(e=mt(e))=="string"||e instanceof vr?dl(i,"updateDoc",r._key,e,t,n):fl(i,"updateDoc",r._key,e),Zo(s,[a.toMutation(r._key,xe.exists(!0))])}function Zo(r,e){const t=Xo(r);return yd(t,e)}function Ad(r,e,t){const n=t.docs.get(e._key),s=new Vd(r);return new dt(r,s,e._key,n,new en(t.hasPendingWrites,t.fromCache),e.converter)}const sa="@firebase/firestore",ia="4.21.0";(function(e,t=!0){Tu(du),hu(new fu("firestore",(n,{instanceIdentifier:s,options:i})=>{const a=n.getProvider("app").getImmediate(),o=new Or(new Oc(n.getProvider("auth-internal")),new Bc(a,n.getProvider("app-check-internal")),Su(a,s),a);return i={useFetchStreams:t,...i},o._setSettings(i),o},"PUBLIC").setMultipleInstances(!0)),ci(sa,ia,e),ci(sa,ia,"esm2020")})();export{Sd as Y,Md as a,Cd as b,kd as g,Ld as s,Od as u};
