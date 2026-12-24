package main

import (
	"cmp"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"time"
)

type entity struct {
	ID      string         `json:"id"`
	Kind    string         `json:"kind"`
	Type    string         `json:"type"`
	Code    string         `json:"code"`
	Site    string         `json:"site_id"`
	Name    string         `json:"name"`
	Notes   string         `json:"notes"`
	Tags    []string       `json:"tags"`
	Attrs   map[string]any `json:"attrs"`
	Facts   map[string]any `json:"facts"`
	Refs    []any          `json:"refs"`
	Rev     int            `json:"rev"`
	Created time.Time      `json:"created_at"`
	Updated time.Time      `json:"updated_at"`
	Gone    *time.Time     `json:"deleted_at,omitempty"`
	from    string         // the house that it was moved out of
}

func newEntity(kind, typ, id, code, site, name string, attrs map[string]any) entity {
	at := time.Now().UTC()
	return entity{ID: id, Kind: kind, Type: typ, Code: code, Site: site, Name: name, Tags: []string{}, Attrs: attrs, Facts: map[string]any{}, Refs: []any{}, Rev: 1, Created: at, Updated: at}
}

func (e entity) summary() map[string]any {
	s := map[string]any{"id": e.ID, "kind": e.Kind, "type": e.Type, "code": e.Code, "name": e.Name, "site_id": e.Site}
	if e.Gone != nil {
		s["deleted"] = true
	}
	return s
}

// What the houses have in them before anything is sent. Two bathrooms cannot be told apart, and nobody said what the nook is for.
var places = []entity{
	newEntity("place", "site", "site_a", "ST-1", "site_a", "Example House", map[string]any{}),
	newEntity("place", "area", "area_a1", "AR-1", "site_a", "Guest Bedroom", map[string]any{"use": "bedroom"}),
	newEntity("place", "area", "area_a2", "AR-2", "site_a", "Lower Bathroom", map[string]any{"use": "bathroom"}),
	newEntity("place", "area", "area_a3", "AR-3", "site_a", "Upper Bathroom", map[string]any{"use": "bathroom"}),
	newEntity("place", "area", "area_a4", "AR-4", "site_a", "Nook", map[string]any{}),
	newEntity("place", "site", "site_b", "ST-2", "site_b", "Example Cabin", map[string]any{}),
	newEntity("place", "area", "area_b1", "AR-5", "site_b", "Cabin Kitchen", map[string]any{"use": "kitchen"}),
}

// seen is all that the person may see, in the order of the names. What is in a house that is not shared with them is not there for them.
func (f *fakes) seen() []entity {
	out := []entity{}
	for _, e := range slices.Concat(places, f.entities) {
		if e.Site == "site_a" && (f.sites == 1 || f.sites == 2) || e.Site == "site_b" && f.sites > 1 {
			out = append(out, e)
		}
	}
	slices.SortStableFunc(out, func(a, b entity) int { return cmp.Compare(a.Name, b.Name) })
	return out
}

func (f *fakes) find(idOrCode string) (entity, bool) {
	l := f.seen()
	i := slices.IndexFunc(l, func(e entity) bool { return e.ID == idOrCode || strings.EqualFold(e.Code, idOrCode) })
	if i < 0 {
		return entity{}, false
	}
	return l[i], true
}

type write struct {
	hash, who string
	id        int
	at        time.Time
	reason    string
	e         entity // as it was written, whatever happened to it since
}

func (w write) result() (int, any) {
	c := map[string]any{"id": w.id, "at": w.at, "actor": w.who, "via": "api", "entities": 1}
	if w.reason != "" {
		c["reason"] = w.reason
	}
	return 201, map[string]any{"changeset": c, "entities": []entity{w.e}, "tmp": map[string]string{"file": w.e.ID}, "unchanged": 0}
}

func refusal(status int, kind, format string, a ...any) (int, any) {
	return status, map[string]any{"kind": kind, "message": fmt.Sprintf(format, a...)}
}

const maxPart, maxParts, maxRequest = 16 << 20, 256, 256 << 20

// fault is something that the real catalog would not take or not say. sendtest and fakes.sh fail when there is one.
func (f *fakes) fault(r *http.Request, format string, a ...any) {
	s := r.Method + " " + r.URL.RequestURI() + ": " + fmt.Sprintf(format, a...)
	f.faults = append(f.faults, s)
	f.note("NOT AS IN openapi.json: %s", s)
}

// catalog answers as the real one does, and holds both sides to openapi.json. who is the caller's principal.
func (f *fakes) catalog(w http.ResponseWriter, r *http.Request, who string) {
	f.mu.Lock()
	op, status, v, meant := f.api.find(r), 0, any(nil), false // meant: it is to be another answer than the real one's
	switch {
	case op == nil:
		f.fault(r, "the app has no use for it, or ../catalog-api.sh does not name it")
		status, v = refusal(404, "not_found", "there is no %s %s", r.Method, r.URL.Path)
		meant = true
	case f.old && strings.Contains(r.URL.Path, "/uploads/"):
		status, v = refusal(404, "not_found", "there is no %s %s", r.Method, r.URL.Path)
		meant = true
	// These two are answered before the file arrives.
	case f.sites == 0:
		status, v = refusal(403, "no_house", "You are signed in as %s, but no house is shared with you yet. Ask admin@example.com.", f.person)
	case f.viewer && r.Method != http.MethodGet:
		status, v = refusal(403, "may_not_write", "You can look at Example House, but not change it. To change things, ask admin@example.com and say that you are %s.", f.person)
	}
	if status == 0 && r.Method == http.MethodPut {
		f.note("receiving part %s", r.PathValue("part")) // sendtest stops a send while this part is on its way
	}
	f.mu.Unlock()
	if status == 0 {
		limit := int64(maxRequest)
		if r.Method == http.MethodPut {
			limit = maxPart
		}
		body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, limit))
		f.mu.Lock()
		if _, big := errors.AsType[*http.MaxBytesError](err); big {
			status, v = refusal(413, "too_large", "the request is larger than %d MiB", limit>>20)
		} else if err != nil {
			status, v = refusal(400, "invalid", "the body did not arrive whole: %v", err)
		} else if err := f.api.request(op, r, body); err != nil {
			f.fault(r, "the catalog refuses this request: %v", err)
			status, v = refusal(400, "invalid", "%v", err)
		} else {
			status, v, meant = f.do(op, r, body, who)
		}
		f.mu.Unlock()
	}
	f.mu.Lock()
	raw, _ := json.Marshal(v)
	if status < 300 {
		f.used[op.OperationID] = true
	}
	if !meant {
		if err := f.api.answer(op, status, raw); err != nil {
			f.fault(r, "the stand-in answers %d, and the catalog does not: %v", status, err)
		}
	}
	f.mu.Unlock()
	answer(w, status, json.RawMessage(raw))
}

func (f *fakes) do(op *operation, r *http.Request, body []byte, who string) (status int, v any, meant bool) {
	key := r.PathValue("key")
	mine := who + "/" + key // nobody has another's parts
	switch op.OperationID {
	case "listEntities":
		status, v = f.list(r)
	case "getEntity":
		status, v = f.detail(r.PathValue("id"))
	case "getCapture":
		return f.capture(r.PathValue("id"))
	case "getUpload":
		list := []map[string]int{}
		for n := range maxParts {
			if b, ok := f.parts[mine][n]; ok {
				list = append(list, map[string]int{"part": n, "size": len(b)})
			}
		}
		status, v = 200, map[string]any{"parts": list}
	case "putUploadPart":
		if len(body) == 0 {
			status, v = refusal(400, "invalid", "the part is empty")
			return
		}
		n, _ := strconv.Atoi(r.PathValue("part"))
		if f.parts[mine] == nil {
			f.parts[mine] = map[int][]byte{}
		}
		f.parts[mine][n] = body
		f.note("part %d, %d bytes", n, len(body))
		status, v = 200, map[string]int{"part": n, "size": len(body)}
	case "finishUpload":
		status, v = f.finish(who, key, mine, body)
	case "createAttachment":
		var up upload
		parts, err := form(r, body)
		if err != nil {
			status, v = refusal(400, "invalid", "%v", err)
			return
		}
		if meta := parts.Value["meta"]; meta != nil {
			_ = json.Unmarshal([]byte(meta[0]), &up)
		}
		head, file, err := content(parts)
		if err != nil {
			status, v = refusal(400, "invalid", "%v", err)
			return
		}
		up.Filename, up.ContentType = head.Filename, cmp.Or(up.ContentType, head.Header.Get("Content-Type"))
		sum := sha256.Sum256(file)
		status, v = f.save(who, r.Header.Get("Idempotency-Key"), hex.EncodeToString(sum[:]), len(file), up)
	default:
		f.fault(r, "the stand-in does not know %s", op.OperationID)
		status, v = refusal(500, "internal", "the stand-in does not know %s", op.OperationID)
	}
	return
}

func (f *fakes) list(r *http.Request) (int, any) {
	site, types, limit := "", []string(nil), 50
	for name, v := range r.URL.Query() {
		switch name {
		case "type":
			types = strings.Split(v[0], ",")
		case "site":
			e, ok := f.find(v[0])
			if !ok {
				return refusal(404, "not_found", "nothing has the id or code %q", v[0])
			}
			site = e.Site
		case "limit":
			if n, _ := strconv.Atoi(v[0]); n > 0 {
				limit = min(n, 500)
			}
		default:
			f.fault(r, "the stand-in does not do %s", name)
		}
	}
	items := slices.DeleteFunc(f.seen(), func(e entity) bool {
		return e.Gone != nil || types != nil && !slices.Contains(types, e.Type) || site != "" && e.Site != site
	})
	page := map[string]any{"total": len(items), "items": items}
	if len(items) > limit {
		page["items"], page["cursor"] = items[:limit], "next"
	}
	return 200, page
}

func (f *fakes) detail(id string) (int, any) {
	e, ok := f.find(id)
	if !ok {
		return refusal(404, "not_found", "nothing has the id or code %q", id)
	}
	path, files, related := []any{}, []entity{}, map[string]any{}
	if e.Type == "area" {
		s, _ := f.find(e.Site)
		path = append(path, s.summary())
	}
	on, _ := e.Attrs["attached_to"].([]string)
	for _, x := range f.seen() {
		if slices.Contains(on, x.ID) {
			related[x.ID] = x.summary()
		}
		if to, _ := x.Attrs["attached_to"].([]string); x.Gone == nil && slices.Contains(to, e.ID) {
			files = append(files, x)
		}
	}
	return 200, map[string]any{"entity": e, "place_path": path, "links": []any{}, "attachments": files, "related": related}
}

func (f *fakes) capture(id string) (status int, v any, meant bool) {
	e, ok := f.find(id)
	if !ok {
		status, v = refusal(404, "not_found", "nothing has the id or code %q", id)
		return
	}
	if e.Type != "capture" {
		status, v = refusal(400, "invalid", "%s is a %s, not a room capture", e.Code, e.Type)
		return
	}
	how := f.reads[e.Code]
	f.note("%s read: %s", e.Code, how)
	c := map[string]any{"capture": e.summary(), "seconds": 75, "said": []any{}, "transcript": false, "audio": true, "complete": true,
		"marks": []any{map[string]any{"id": "s001", "t": 3.5, "photo": true, "state": "open"}}, "problems": []string{"The app was stopped while it recorded, so the last moments may be missing."}}
	if s, ok := e.Attrs["session"]; ok {
		c["session"] = s
	}
	switch how {
	case "unread":
		c["marks"], c["marks_unknown"], c["audio"], c["complete"], c["seconds"], c["problems"] = []any{}, true, false, false, 0, []string{"The file is not a whole zip, so nothing in it can be read."}
	case "part":
		c["complete"], c["problems"] = false, []string{} // it need not say what is missing
	case "cut":
		c["problems"] = []string{"A sentence that no version of the app knows."}
	case "older":
		delete(c, "complete")
		meant = true
	case "olderpart":
		delete(c, "complete")
		c["problems"] = []string{"Recorded, and not in the file: mesh.ply."}
		meant = true
	case "fail":
		status, v = refusal(500, "internal", "internal error")
		return
	case "odd":
		return 200, map[string]any{"ok": true}, true
	}
	return 200, c, meant
}

// upload is what is said of a file.
type upload struct {
	Type        string         `json:"type"`
	Name        string         `json:"name"`
	Caption     string         `json:"caption"`
	Date        string         `json:"date"`
	AttachedTo  []string       `json:"attached_to"`
	SiteID      string         `json:"site_id"`
	Tags        []string       `json:"tags"`
	ContentType string         `json:"content_type"`
	Reason      string         `json:"reason"`
	Attrs       map[string]any `json:"attrs"`
	Filename    string         `json:"filename"`
}

func (f *fakes) finish(who, key, mine string, body []byte) (int, any) {
	var fin struct {
		Parts            int
		SHA256, Filename string
		Meta             upload
	}
	if err := json.Unmarshal(body, &fin); err != nil {
		return refusal(400, "invalid", "the body is not valid: %v", err)
	}
	sum := strings.ToLower(fin.SHA256)
	if b, err := hex.DecodeString(sum); err != nil || len(b) != sha256.Size {
		return refusal(400, "invalid", "sha256 is not a SHA-256 in hex")
	}
	if fin.Parts < 1 || fin.Parts > maxParts {
		return refusal(400, "invalid", "parts is not 1 to %d", maxParts)
	}
	fin.Meta.Filename = fin.Filename
	size := 0
	if _, again := f.writes[key]; !again {
		h := sha256.New()
		for n := range fin.Parts {
			b, ok := f.parts[mine][n]
			if !ok {
				return refusal(400, "invalid", "part %d has not arrived", n)
			}
			h.Write(b)
			size += len(b)
		}
		if hex.EncodeToString(h.Sum(nil)) != sum {
			delete(f.parts, mine)
			return refusal(400, "invalid", "the parts do not make the file that was promised; send them again")
		}
	}
	status, v := f.save(who, key, sum, size, fin.Meta)
	if status == 201 {
		delete(f.parts, mine)
	}
	return status, v
}

var prefixes = map[string]string{"capture": "CP", "photo": "PH", "document": "DC"}

const alreadySaved = "this was already saved"

// elsewhere refuses what is there already, in a house that the person does not see. An old catalog has only the words.
func (f *fakes) elsewhere() (int, any) {
	status, v := refusal(409, "conflict", alreadySaved)
	if !f.old {
		v.(map[string]any)["code"] = "saved_elsewhere"
	}
	return status, v
}

// save makes the record of a file, or says what it made for the same key.
func (f *fakes) save(who, key, sum string, size int, up upload) (int, any) {
	raw, _ := json.Marshal(up)
	hash := sum + string(raw)
	if had, ok := f.writes[key]; ok && key != "" {
		_, sees := f.find(had.e.ID)
		switch {
		case had.who != who:
			return refusal(409, "conflict", "someone else has used that Idempotency-Key; use a new one")
		case !sees:
			return f.elsewhere()
		case had.hash != hash:
			status, v := refusal(409, "conflict", "this was already saved, before what you changed since")
			v.(map[string]any)["conflicts"] = []any{map[string]any{"entity": had.e.summary(), "code": "already_saved", "message": "saved as " + had.e.Code, "changeset_id": had.id, "actor": had.who}}
			return status, v
		}
		f.note("%s again: nothing new", up.Filename)
		return had.result()
	}
	if size == 0 {
		return refusal(400, "invalid", "the file is empty")
	}
	if up.Type == "" {
		up.Type = "document"
		if strings.HasPrefix(up.ContentType, "image/") {
			up.Type = "photo"
		}
	}
	problems := []any{}
	bad := func(field, code, format string, a ...any) {
		problems = append(problems, map[string]any{"op": 0, "field": field, "code": code, "message": fmt.Sprintf(format, a...)})
	}
	attrs := map[string]any{"filename": up.Filename, "sha256": sum, "size": size, "content_type": up.ContentType, "object_key": "attachments/" + sum[:16]}
	if prefixes[up.Type] == "" {
		bad("type", "unknown_type", "there is no type %q", up.Type)
	}
	name := cmp.Or(up.Name, up.Filename)
	if len(name) > 200 {
		bad("name", "invalid", "name is %d bytes", len(name))
	}
	for _, t := range up.Tags {
		if t = strings.TrimSpace(t); t == "" || len(t) > 60 {
			bad("tags", "invalid", "%q is not a tag", t)
		}
	}
	if up.Date != "" {
		if _, err := time.Parse(time.DateOnly, up.Date); err != nil {
			bad("attrs.date", "invalid", "%q is not a date", up.Date)
		}
		attrs["date"] = up.Date
	}
	if up.Caption != "" {
		attrs["caption"] = up.Caption
	}
	for k, v := range up.Attrs {
		if _, text := v.(string); up.Type != "capture" || k != "session" {
			bad("attrs."+k, "unknown_field", "%s has no attribute %q", up.Type, k)
		} else if !text {
			bad("attrs."+k, "invalid", "%s is not a string", k)
		}
		attrs[k] = v
	}
	site, on := up.SiteID, []string{}
	for _, id := range up.AttachedTo {
		e, ok := f.find(id)
		switch {
		case !ok:
			bad("attrs.attached_to", "not_found", "nothing has the id or code %q", id)
		case e.Gone != nil:
			bad("attrs.attached_to", "deleted", "%s %s is deleted", e.Type, e.Code)
		default:
			on, site = append(on, e.ID), cmp.Or(site, e.Site)
		}
	}
	if len(on) > 0 {
		attrs["attached_to"] = on
	}
	if site == "" && len(problems) == 0 {
		bad("site_id", "required", "the site of the new %s is not known", up.Type)
	}
	if len(problems) > 0 {
		status, v := refusal(400, "invalid", "nothing was written: %d problem(s)", len(problems))
		v.(map[string]any)["errors"] = problems
		return status, v
	}
	// A capture that was moved is taken again in neither of its two houses, but where it is now if it cannot be read there.
	for _, e := range f.entities {
		if up.Type == "capture" && e.from != "" && e.Gone == nil && e.Attrs["sha256"] == sum && (site == e.from || site == e.Site && f.reads[e.Code] != "unread") {
			if _, sees := f.find(e.ID); !sees {
				return f.elsewhere()
			}
			status, v := refusal(409, "conflict", alreadySaved)
			v.(map[string]any)["conflicts"] = []any{map[string]any{"entity": e.summary(), "code": "already_saved", "message": "saved as " + e.Code}}
			return status, v
		}
	}
	n := 1
	for _, e := range f.entities {
		if e.Type == up.Type {
			n++
		}
	}
	e := newEntity("attachment", up.Type, up.Type+"_"+random16(), fmt.Sprintf("%s-%d", prefixes[up.Type], n), site, name, attrs)
	e.Tags = append(e.Tags, up.Tags...)
	f.entities = append(f.entities, e)
	w := write{hash, who, len(f.entities), e.Created, up.Reason, e}
	if key != "" {
		f.writes[key] = w
	}
	f.note("kept %s as %s", up.Filename, e.Code)
	return w.result()
}

func random16() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	for i := range b {
		b[i] = "0123456789abcdefghjkmnpqrstvwxyz"[b[i]&31]
	}
	return string(b)
}
