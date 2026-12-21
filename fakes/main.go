// Local stand-ins for the login page and the house catalog, to try the app against without the real ones:
//
//	https://access.iap.localhost:PORT    the issuer: consent page and token address, as iap-authz answers them
//	https://catalog.iap.localhost:PORT   the catalog's part of the API the app uses, behind a check of the token
//	http://127.0.0.1:CONTROL             what went on (GET /) and how to make things go wrong (GET /set?...)
//
// PORT and CONTROL are free ports, so that two checkouts never meet, unless FAKES_PORT and FAKES_CONTROL say which. -ports names the file they are written to.
//
// main_test.go signs in to it with the real client, github.com/R167/iap/iapclient. Nothing is kept, and no credential is printed.
// /set takes: person=, allow=0|1 (is there a grant), edit=0|1 (may the person change the house, or only view it), revoke=1, lose=N (cut the connection after N more bytes to the catalog), down=0|1|2 (2: the catalog only, not the sign-in),
// speed=N (bytes a second, 0 as fast as it goes), old=0|1 (a catalog that takes no parts), sites=1|2, move=CP-1 (to the second house),
// delete=CP-1, reset=1, and what the catalog can read of a capture: good=CP-1 (as they all are at first), unread=CP-1 (nothing), part=CP-1
// (not all of it), cut=CP-1 (all, with a sentence the app does not know), older=CP-1 and olderpart=CP-1 (as a catalog that does not say whether it is complete), fail=CP-1 (an error instead of an answer), odd=CP-1 (an answer that makes no sense)
package main

import (
	"cmp"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base32"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"html/template"
	"io"
	"log"
	"math/big"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

const suffix = ".iap.localhost"

type registration struct {
	pattern         string
	refresh         string
	retired         map[string]bool // replaced, and the new one not used yet: still good
	spent           map[string]bool // replaced, and the new one used: using it again ends the registration
	revoked         bool
	expires         time.Time
	rotations, uses int
}

type code struct {
	challenge string
	reg       *registration
	expires   time.Time
}

type token struct {
	reg       *registration
	host, who string
	expires   time.Time
}

type entity struct {
	ID    string         `json:"id"`
	Code  string         `json:"code"`
	Type  string         `json:"type"`
	Name  string         `json:"name"`
	Site  string         `json:"site_id"`
	Gone  string         `json:"deleted_at,omitempty"`
	Tags  []string       `json:"tags"`
	Attrs map[string]any `json:"attrs"`
}

type write struct {
	hash string
	e    entity
}

type fakes struct {
	mu       sync.Mutex
	person   string
	allow    bool
	viewer   bool // the person may look at the house and not change it
	down     int64
	old      bool
	lose     int64 // -1: do not
	speed    int64
	sites    int
	codes    map[string]code
	regs     []*registration
	tokens   map[string]token
	parts    map[string]map[int][]byte
	writes   map[string]write
	entities []entity
	reads    map[string]string // by code: what the catalog says when asked what is in it
	log      []string
	upstream http.Handler // a real catalog, when given
}

func newFakes() *fakes {
	f := &fakes{person: "you@example.com", allow: true, lose: -1, sites: 1}
	f.reset()
	return f
}

func (f *fakes) reset() {
	f.codes, f.regs, f.tokens, f.parts, f.writes, f.reads, f.entities, f.log = map[string]code{}, nil, map[string]token{}, map[string]map[int][]byte{}, map[string]write{}, map[string]string{}, nil, nil
}

func secret(prefix string) string {
	b := make([]byte, 32)
	_, _ = rand.Read(b)
	return prefix + base64.RawURLEncoding.EncodeToString(b)
}

func (f *fakes) note(format string, a ...any) {
	f.log = append(f.log, time.Now().Format("15:04:05 ")+fmt.Sprintf(format, a...))
}

func answer(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func (f *fakes) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	host, _, _ := net.SplitHostPort(r.Host)
	if host == "" {
		host = r.Host
	}
	switch host {
	case "access" + suffix:
		f.issuer(w, r)
	case "catalog" + suffix:
		f.gate(w, r)
	default:
		http.NotFound(w, r)
	}
}

// --- the issuer ---

var (
	segment   = regexp.MustCompile(`^[a-z0-9][a-z0-9._-]{0,62}$`)
	stateRE   = regexp.MustCompile(`^[A-Za-z0-9._~-]{16,128}$`)
	challenge = regexp.MustCompile(`^[A-Za-z0-9_-]{43}$`)
	verifier  = regexp.MustCompile(`^[A-Za-z0-9._~-]{43,128}$`)
)

var page = template.Must(template.New("").Parse(`<!doctype html><html lang="en"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Register an agent</title>
<style>:root{color-scheme:light dark}body{font:16px/1.45 system-ui;margin:24px auto;max-width:640px;padding:0 16px}code{font-size:.92em;overflow-wrap:anywhere}.code{display:block;font-size:18px;padding:12px;border:1px solid #8888;border-radius:8px;user-select:all;-webkit-user-select:all}
button,.b{font:inherit;padding:10px 18px;border-radius:8px;border:1px solid #8888;text-decoration:none;color:inherit;background:none}button{background:#2563eb;color:#fff;border:0}.r{display:flex;gap:10px}.k{opacity:.6;font-size:13px}</style>
<p class="k">LOCAL STAND-IN, not the real login page</p>
{{if .Code}}<h1>Paste this code into the terminal</h1><p>Registered <code>{{.Pattern}}</code> for <code>{{.Person}}</code>.</p>
<code class="code" id="login-code">{{.Code}}</code><p>Single use, valid 5 minutes. Mix-up check <code>{{.Check}}</code></p>
{{else}}<h1>Register this agent?</h1><p>A command-line agent on <code>{{.Machine}}</code> asks to act for you as <code>{{.Pattern}}</code>, until it goes 30 days without use or you revoke it.</p>
{{if .Headless}}<p>Signed in as <code>{{.Person}}</code>. Mix-up check <code>{{.Check}}</code></p>{{end}}
<div class="r"><form method="post" action="/agents/authorize">{{range $k, $v := .Fields}}<input type="hidden" name="{{$k}}" value="{{$v}}">{{end}}<button>Register</button></form><a class="b" href="{{.Cancel}}">Cancel</a></div>{{end}}`))

func (f *fakes) issuer(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	switch r.Method + " " + r.URL.Path {
	case "GET /agents/authorize", "POST /agents/authorize":
		f.authorize(w, r)
	case "POST /api/agent/token":
		f.token(w, r)
	case "GET /":
		fmt.Fprintf(w, "The access page would list the registrations here.")
	default:
		http.NotFound(w, r)
	}
}

func (f *fakes) authorize(w http.ResponseWriter, r *http.Request) {
	get := r.URL.Query().Get
	if r.Method == http.MethodPost {
		if o := r.Header.Get("Origin"); o != "https://"+r.Host {
			http.Error(w, "cross-origin", http.StatusForbidden)
			return
		}
		r.Body = http.MaxBytesReader(w, r.Body, 8<<10)
		get = r.PostFormValue
	}
	machine, program, ch, state := strings.ToLower(get("machine")), strings.ToLower(get("program")), get("code_challenge"), get("state")
	headless := get("mode") == "headless"
	port, _ := strconv.Atoi(get("port"))
	bad := ""
	switch {
	case !segment.MatchString(machine) || !segment.MatchString(program):
		bad = "machine and program"
	case get("code_challenge_method") != "S256" || !challenge.MatchString(ch):
		bad = "want a PKCE S256 code_challenge"
	case !headless && get("mode") != "":
		bad = "mode must be headless or absent"
	case headless && (get("port") != "" || state != ""):
		bad = "a headless login takes no port or state"
	case !headless && (port < 1024 || port > 65535):
		bad = "port must be 1024-65535"
	case !headless && !stateRE.MatchString(state):
		bad = "state must be 16-128 URL-safe characters"
	}
	if bad != "" {
		http.Error(w, "bad login request: "+bad, http.StatusBadRequest)
		return
	}
	callback := func(q url.Values) string { return "http://127.0.0.1:" + strconv.Itoa(port) + "/callback?" + q.Encode() }
	sum := sha256.Sum256([]byte("iap login request\x00" + ch))
	check := base32.StdEncoding.EncodeToString(sum[:5])
	v := map[string]any{"Person": f.person, "Machine": machine, "Pattern": "agent:user:" + f.person + ":" + machine + ":" + program + ":*", "Headless": headless, "Check": check[:4] + "-" + check[4:], "Cancel": "/"}
	w.Header().Set("Content-Security-Policy", "frame-ancestors 'none'")
	w.Header().Set("X-Frame-Options", "DENY")
	w.Header().Set("Referrer-Policy", "same-origin")
	if r.Method == http.MethodGet {
		fields := map[string]string{"machine": machine, "program": program, "code_challenge": ch, "code_challenge_method": "S256"}
		if headless {
			fields["mode"] = "headless"
		} else {
			fields["port"], fields["state"] = strconv.Itoa(port), state
			v["Cancel"] = template.URL(callback(url.Values{"error": {"access_denied"}, "state": {state}}))
		}
		v["Fields"] = fields
		_ = page.Execute(w, v)
		return
	}
	reg := &registration{pattern: v["Pattern"].(string), expires: time.Now().Add(30 * 24 * time.Hour), retired: map[string]bool{}, spent: map[string]bool{}}
	f.regs = append(f.regs, reg)
	c, ttl := secret(""), time.Minute
	if headless {
		ttl = 5 * time.Minute
	}
	f.codes[c] = code{ch, reg, time.Now().Add(ttl)}
	f.note("registered %s (headless %t)", reg.pattern, headless)
	if !headless {
		http.Redirect(w, r, callback(url.Values{"code": {c}, "state": {state}}), http.StatusSeeOther)
		return
	}
	v["Code"] = c
	w.Header().Set("Cache-Control", "no-store")
	_ = page.Execute(w, v)
}

func refuse(w http.ResponseWriter, status int, why string) {
	answer(w, status, map[string]string{"error": why})
}

func (f *fakes) token(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 8<<10)
	if f.down == 1 {
		refuse(w, 503, "temporarily_unavailable")
		return
	}
	switch r.PostFormValue("grant_type") {
	case "authorization_code":
		c, ok := f.codes[r.PostFormValue("code")]
		delete(f.codes, r.PostFormValue("code")) // a wrong try spends it, too
		sum := sha256.Sum256([]byte(r.PostFormValue("code_verifier")))
		if !ok || time.Now().After(c.expires) || !verifier.MatchString(r.PostFormValue("code_verifier")) || base64.RawURLEncoding.EncodeToString(sum[:]) != c.challenge {
			f.note("code refused")
			refuse(w, 400, "invalid_grant")
			return
		}
		c.reg.refresh = secret("iapr_")
		f.note("signed in")
		answer(w, 200, map[string]any{"refresh_token": c.reg.refresh, "principal": c.reg.pattern, "expires_at": c.reg.expires.UTC().Format(time.RFC3339), "external_audience_suffixes": []string{}})
	case "refresh_token":
		f.mint(w, r)
	default:
		refuse(w, 400, "unsupported_grant_type")
	}
}

func (f *fakes) mint(w http.ResponseWriter, r *http.Request) {
	had, session, host := r.PostFormValue("refresh_token"), r.PostFormValue("session"), r.PostFormValue("audience")
	var reg *registration
	for _, x := range f.regs {
		if x.refresh == had || x.retired[had] || x.spent[had] {
			reg = x
		}
	}
	if !segment.MatchString(session) {
		refuse(w, 400, "invalid_request")
		return
	}
	if !strings.HasSuffix(host, suffix) {
		refuse(w, 400, "invalid_target")
		return
	}
	if reg == nil || had == "" || reg.revoked || time.Now().After(reg.expires) {
		f.note("refresh credential refused: revoked or unknown")
		refuse(w, 400, "invalid_grant")
		return
	}
	if reg.spent[had] {
		reg.revoked = true
		f.note("REUSED a refresh credential that was replaced: registration revoked")
		answer(w, 400, map[string]string{"error": "invalid_grant", "reason": "reused"})
		return
	}
	body := map[string]any{}
	reg.uses++
	if had == reg.refresh {
		for k := range reg.retired {
			reg.spent[k] = true
		}
		clear(reg.retired)
	}
	// The real one does this once a day; here it is every time, with no grace, so that a client that loses one is found out.
	if r.PostFormValue("rotate") == "1" {
		reg.retired[reg.refresh] = true
		reg.refresh = secret("iapr_")
		reg.rotations++
		reg.expires = time.Now().Add(30 * 24 * time.Hour)
		body["refresh_token"], body["registration_expires_at"] = reg.refresh, reg.expires.UTC().Format(time.RFC3339)
	}
	who := strings.TrimSuffix(reg.pattern, "*") + session
	body["principal"] = who
	if !f.allow {
		f.note("no grant for %s on %s", who, host)
		body["error"], body["host"] = "forbidden", host
		answer(w, 403, body)
		return
	}
	t := secret("at-")
	f.tokens[t] = token{reg, host, who, time.Now().Add(time.Hour)}
	body["access_token"], body["token_type"], body["expires_in"] = t, "Bearer", 3600
	f.note("access token for %s", host)
	answer(w, 200, body)
}

// --- the catalog, behind its gate ---

func (f *fakes) gate(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	raw, _ := strings.CutPrefix(r.Header.Get("Proxy-Authorization"), "Bearer ")
	t, ok := f.tokens[raw]
	allowed, down, up := f.allow, f.down > 0, f.upstream
	f.mu.Unlock()
	r.Header.Del("Proxy-Authorization")
	switch {
	case raw == "" && strings.HasPrefix(r.URL.Path, "/e/"): // the web page, which the app opens in the browser
		fmt.Fprintf(w, "LOCAL STAND-IN: the catalog's page of %s", template.HTMLEscapeString(r.URL.Path[3:]))
		return
	case raw == "":
		http.Redirect(w, r, "https://accounts.example/sign-in", http.StatusFound) // what a browser gets
		return
	case !ok || t.host != "catalog"+suffix || t.reg.revoked || time.Now().After(t.expires):
		w.Header().Set("WWW-Authenticate", `Bearer realm="iap", error="invalid_token"`)
		answer(w, 401, map[string]string{"error": "invalid_token"})
		return
	case !allowed:
		answer(w, 403, map[string]string{"error": "forbidden", "principal": t.who})
		return
	case down:
		http.Error(w, "no available server", http.StatusServiceUnavailable)
		return
	}
	r.Body = &line{f: f, r: r.Body}
	if up != nil {
		up.ServeHTTP(w, r)
		return
	}
	f.catalog(w, r)
}

// line is a slow connection, or one that breaks.
type line struct {
	f *fakes
	r io.ReadCloser
}

func (l *line) Close() error { return l.r.Close() }
func (l *line) Read(p []byte) (int, error) {
	l.f.mu.Lock()
	speed := l.f.speed
	l.f.mu.Unlock()
	if speed > 0 {
		p = p[:min(len(p), 32<<10)]
	}
	n, err := l.r.Read(p)
	if speed > 0 {
		time.Sleep(time.Duration(n) * time.Second / time.Duration(speed))
	}
	l.f.mu.Lock()
	defer l.f.mu.Unlock()
	if l.f.lose >= 0 && n > 0 {
		if l.f.lose -= int64(n); l.f.lose < 0 {
			l.f.lose = -1
			l.f.note("cut the connection")
			if l.f.upstream != nil { // read by the proxy, off the handler's goroutine: its ErrorHandler does it
				return 0, io.ErrUnexpectedEOF
			}
			panic(http.ErrAbortHandler)
		}
	}
	return n, err
}

func (f *fakes) catalog(w http.ResponseWriter, r *http.Request) {
	p, _ := strings.CutPrefix(r.URL.Path, "/api/v1/")
	say := func(status int, kind, msg string) { answer(w, status, map[string]string{"kind": kind, "message": msg}) }
	key, part, _ := strings.Cut(strings.TrimPrefix(p, "uploads/"), "/")
	if strings.HasPrefix(p, "uploads/") && f.old {
		say(404, "not_found", "there is no "+r.Method+" "+r.URL.Path)
		return
	}
	f.mu.Lock()
	viewer := f.viewer
	f.mu.Unlock()
	if viewer && r.Method != "GET" {
		say(403, "may_not_write", "You can look at Example House, but not change it. To change things, ask admin@example.com and say that you are "+f.person+".")
		return
	}
	switch {
	case r.Method == "GET" && p == "entities":
		f.mu.Lock()
		defer f.mu.Unlock()
		items := []entity{}
		if r.URL.Query().Get("type") == "site" {
			items = []entity{{ID: "site_a", Code: "ST-1", Type: "site", Name: "Example House"}, {ID: "site_b", Code: "ST-2", Type: "site", Name: "Example Cabin"}}[:f.sites]
		} else {
			items = append(items, f.entities...)
		}
		answer(w, 200, map[string]any{"items": items, "total": len(items)})
	case r.Method == "GET" && strings.HasPrefix(p, "entities/"):
		f.mu.Lock()
		defer f.mu.Unlock()
		for _, e := range f.entities {
			if e.ID == p[len("entities/"):] {
				answer(w, 200, map[string]any{"entity": e})
				return
			}
		}
		say(404, "not_found", "nothing has that id")
	case r.Method == "GET" && strings.HasPrefix(p, "attachments/") && strings.HasSuffix(p, "/capture"):
		f.mu.Lock()
		defer f.mu.Unlock()
		for _, e := range f.entities {
			if e.ID != strings.TrimSuffix(strings.TrimPrefix(p, "attachments/"), "/capture") {
				continue
			}
			if e.Type != "capture" {
				break
			}
			how := f.reads[e.Code]
			f.note("%s read: %s", e.Code, how)
			c := map[string]any{"capture": map[string]any{"id": e.ID, "code": e.Code, "type": e.Type, "name": e.Name}, "session": "2030", "seconds": 75, "said": []any{}, "transcript": false, "audio": true, "complete": true,
				"marks": []any{map[string]any{"id": "s001", "t": 3.5, "photo": true, "state": "open"}}, "problems": []string{"The app was stopped while it recorded, so the last moments may be missing."}}
			switch how {
			case "unread":
				c["marks"], c["marks_unknown"], c["audio"], c["complete"], c["problems"] = []any{}, true, false, false, []string{"The file is not a whole zip, so nothing in it can be read."}
			case "part":
				c["complete"], c["problems"] = false, []string{} // it need not say what is missing
			case "cut":
				c["problems"] = []string{"A sentence that no version of the app knows."}
			case "older":
				delete(c, "complete")
			case "olderpart":
				delete(c, "complete")
				c["problems"] = []string{"Recorded, and not in the file: mesh.ply."}
			case "fail":
				say(500, "internal", "the object store did not answer")
				return
			case "odd":
				c = map[string]any{"ok": true}
			}
			answer(w, 200, c)
			return
		}
		say(404, "not_found", "there is no such capture")
	case r.Method == "GET" && strings.HasPrefix(p, "uploads/"):
		f.mu.Lock()
		defer f.mu.Unlock()
		list := []map[string]int{}
		for n, b := range f.parts[key] {
			list = append(list, map[string]int{"part": n, "size": len(b)})
		}
		sort.Slice(list, func(i, j int) bool { return list[i]["part"] < list[j]["part"] })
		answer(w, 200, map[string]any{"parts": list})
	case r.Method == "PUT" && part != "":
		n, err := strconv.Atoi(part)
		b, rerr := io.ReadAll(http.MaxBytesReader(w, r.Body, 16<<20))
		if err != nil || rerr != nil || len(b) == 0 {
			say(400, "invalid", "the part did not arrive whole")
			return
		}
		f.mu.Lock()
		defer f.mu.Unlock()
		if f.parts[key] == nil {
			f.parts[key] = map[int][]byte{}
		}
		f.parts[key][n] = b
		f.note("part %d, %d bytes", n, len(b))
		answer(w, 200, map[string]int{"part": n, "size": len(b)})
	case r.Method == "POST" && strings.HasPrefix(p, "uploads/"):
		var fin struct {
			Parts            int
			SHA256, Filename string
			Meta             map[string]any
		}
		if err := json.NewDecoder(r.Body).Decode(&fin); err != nil {
			say(400, "invalid", "the body is not valid")
			return
		}
		f.mu.Lock()
		defer f.mu.Unlock()
		if _, done := f.writes[key]; !done {
			h := sha256.New()
			for n := range fin.Parts {
				h.Write(f.parts[key][n])
			}
			if hex.EncodeToString(h.Sum(nil)) != fin.SHA256 {
				delete(f.parts, key)
				say(400, "invalid", "the parts do not make the file that was promised; send them again")
				return
			}
		}
		delete(f.parts, key)
		f.store(w, key, fin.SHA256, fin.Filename, fin.Meta)
	case r.Method == "POST" && p == "attachments":
		if err := r.ParseMultipartForm(32 << 20); err != nil {
			say(400, "invalid", err.Error())
			return
		}
		file, head, err := r.FormFile("file")
		var meta map[string]any
		if err != nil || json.Unmarshal([]byte(r.FormValue("meta")), &meta) != nil {
			say(400, "invalid", `there is no "file" or "meta"`)
			return
		}
		h := sha256.New()
		_, _ = io.Copy(h, file)
		f.mu.Lock()
		defer f.mu.Unlock()
		f.store(w, r.Header.Get("Idempotency-Key"), hex.EncodeToString(h.Sum(nil)), head.Filename, meta)
	default:
		say(404, "not_found", "there is no "+r.Method+" "+r.URL.Path)
	}
}

func (f *fakes) store(w http.ResponseWriter, key, sum, filename string, meta map[string]any) {
	raw, _ := json.Marshal(meta)
	hash := sum + string(raw)
	if had, ok := f.writes[key]; ok {
		if had.hash != hash {
			answer(w, 409, map[string]any{"kind": "conflict", "message": "this was already saved, before what you changed since", "conflicts": []any{map[string]any{"code": "already_saved", "entity": had.e}}})
			return
		}
		f.note("%s again: nothing new", filename)
		answer(w, 201, map[string]any{"entities": []entity{had.e}})
		return
	}
	site := ""
	if on, _ := meta["attached_to"].([]any); len(on) == 1 {
		site, _ = on[0].(string)
	}
	for _, e := range f.entities {
		if e.ID == site {
			site = e.Site
		}
	}
	prefix, n := map[string]string{"capture": "CP", "photo": "PH"}[meta["type"].(string)], 1
	for _, e := range f.entities {
		if strings.HasPrefix(e.Code, prefix) {
			n++
		}
	}
	e := entity{ID: meta["type"].(string) + "_" + secret("")[:12], Code: fmt.Sprintf("%s-%d", prefix, n), Type: meta["type"].(string), Name: meta["name"].(string), Site: site,
		Attrs: map[string]any{"filename": filename, "sha256": sum, "attached_to": meta["attached_to"], "caption": meta["caption"]}}
	if t, ok := meta["tags"].([]any); ok {
		for _, x := range t {
			e.Tags = append(e.Tags, x.(string))
		}
	}
	f.entities, f.writes[key] = append(f.entities, e), write{hash, e}
	f.note("kept %s as %s", filename, e.Code)
	answer(w, 201, map[string]any{"entities": []entity{e}})
}

// --- the controls ---

func (f *fakes) control(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if r.URL.Path == "/set" {
		for k, v := range r.URL.Query() {
			n, _ := strconv.ParseInt(v[0], 10, 64)
			switch k {
			case "person":
				f.person = v[0]
			case "allow":
				f.allow = n == 1
			case "edit":
				f.viewer = n == 0
			case "revoke":
				for _, x := range f.regs {
					x.revoked = true
				}
			case "lose":
				f.lose = n
			case "down":
				f.down = n
			case "speed":
				f.speed = n
			case "old":
				f.old = n == 1
			case "sites":
				f.sites = int(min(max(n, 1), 2))
			case "move", "delete":
				for i := range f.entities {
					if e := &f.entities[i]; e.Code == v[0] && k == "move" {
						e.Site = "site_b"
					} else if e.Code == v[0] {
						e.Gone = time.Now().UTC().Format(time.RFC3339)
					}
				}
			case "good", "unread", "part", "cut", "older", "olderpart", "fail", "odd":
				f.reads[v[0]] = k
			case "reset":
				f.reset()
				f.allow, f.viewer, f.down, f.old, f.lose, f.speed, f.sites = true, false, 0, false, -1, 0, 1
			default:
				http.Error(w, "unknown: "+k, http.StatusBadRequest)
				return
			}
		}
	}
	rot, uses := 0, 0
	for _, x := range f.regs {
		rot, uses = rot+x.rotations, uses+x.uses
	}
	waiting := 0
	for _, p := range f.parts {
		waiting += len(p)
	}
	answer(w, 200, map[string]any{"registrations": len(f.regs), "rotations": rot, "grants": uses, "parts_waiting": waiting, "entities": append([]entity{}, f.entities...), "log": append([]string{}, f.log...)})
}

// certificate makes a CA and a certificate of its own, with the keys in memory only; what it returns in DER is the CA to trust.
func certificate() (tls.Certificate, []byte, error) {
	caKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	ca := &x509.Certificate{SerialNumber: big.NewInt(time.Now().UnixNano()), Subject: pkix.Name{CommonName: "Room Capture stand-ins"}, NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(7 * 24 * time.Hour),
		IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign, PermittedDNSDomainsCritical: true, PermittedDNSDomains: []string{"localhost"}}
	caDER, err := x509.CreateCertificate(rand.Reader, ca, ca, &caKey.PublicKey, caKey)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return tls.Certificate{}, nil, err
	}
	leaf := &x509.Certificate{SerialNumber: big.NewInt(2), Subject: pkix.Name{CommonName: "stand-ins"}, NotBefore: ca.NotBefore, NotAfter: ca.NotAfter, KeyUsage: x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}, DNSNames: []string{"access" + suffix, "catalog" + suffix}}
	der, err := x509.CreateCertificate(rand.Reader, leaf, ca, &key.PublicKey, caKey)
	return tls.Certificate{Certificate: [][]byte{der, caDER}, PrivateKey: key}, caDER, err
}

func main() {
	ca := flag.String("ca", "../build/fakes/ca.der", "where to write the certificate to trust")
	ports := flag.String("ports", "", "where to write PORT and CONTROL, once both answer")
	real := flag.String("catalog", "", "a real catalog to pass requests on to, http://127.0.0.1:PORT, instead of the built-in one")
	flag.Parse()
	f := newFakes()
	if *real != "" {
		u, err := url.Parse(*real)
		if err != nil {
			log.Fatal(err)
		}
		p := httputil.NewSingleHostReverseProxy(u)
		p.ErrorHandler = func(http.ResponseWriter, *http.Request, error) { panic(http.ErrAbortHandler) }
		f.upstream = p
	}
	cert, der, err := certificate()
	if err != nil {
		log.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Dir(*ca), 0o755); err != nil {
		log.Fatal(err)
	}
	if err := os.WriteFile(*ca, der, 0o644); err != nil {
		log.Fatal(err)
	}
	listen := func(env string) (net.Listener, int) {
		l, err := net.Listen("tcp", "127.0.0.1:"+cmp.Or(os.Getenv(env), "0"))
		if err != nil {
			log.Fatal(err)
		}
		return l, l.Addr().(*net.TCPAddr).Port
	}
	control, controlPort := listen("FAKES_CONTROL")
	web, port := listen("FAKES_PORT")
	go func() { log.Fatal(http.Serve(control, http.HandlerFunc(f.control))) }()
	log.Printf("login page https://access%s:%d, catalog https://catalog%s:%d, controls http://127.0.0.1:%d", suffix, port, suffix, port, controlPort)
	if *ports != "" {
		if err := os.WriteFile(*ports, fmt.Appendf(nil, "PORT=%d CONTROL=%d\n", port, controlPort), 0o644); err != nil {
			log.Fatal(err)
		}
	}
	s := &http.Server{Handler: f, TLSConfig: &tls.Config{Certificates: []tls.Certificate{cert}}, ReadHeaderTimeout: 10 * time.Second}
	log.Fatal(s.ServeTLS(web, "", ""))
}
