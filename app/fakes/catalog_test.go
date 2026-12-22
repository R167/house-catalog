package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type tester struct {
	*testing.T
	f *fakes
}

// ask gives the answer, which has to have that status, and that kind if it is a refusal.
func (t tester) ask(want int, kind, method, path, contentType, body string, headers ...string) map[string]any {
	t.Helper()
	r, w := httptest.NewRequest(method, "/api/v1/"+path, strings.NewReader(body)), httptest.NewRecorder()
	if contentType != "" {
		r.Header.Set("Content-Type", contentType)
	}
	for i := 0; i < len(headers); i += 2 {
		r.Header.Set(headers[i], headers[i+1])
	}
	t.f.catalog(w, r, "agent:user:you@example.com:iphone:room-capture:app")
	var v map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &v); err != nil || w.Code != want || kind != "" && v["kind"] != kind {
		t.Errorf("%s %s: %d %s, not %d %s", method, path, w.Code, w.Body, want, kind)
	}
	return v
}

func (t tester) attach(want int, kind, key, meta string) map[string]any {
	t.Helper()
	b := &bytes.Buffer{}
	m := multipart.NewWriter(b)
	_ = m.WriteField("meta", meta)
	p, _ := m.CreateFormFile("file", "a.zip")
	_, _ = p.Write([]byte("a zip"))
	m.Close()
	return t.ask(want, kind, "POST", "attachments", m.FormDataContentType(), b.String(), "Idempotency-Key", key)
}

// Every answer that the stand-in has is one that openapi.json allows.
func TestAnswersAreTheCatalogs(tt *testing.T) {
	t := tester{tt, newFakes()}
	get := func(want int, kind, path string) map[string]any {
		t.Helper()
		return t.ask(want, kind, "GET", path, "", "")
	}
	const key, form, bin = "room-capture.test.0001", "application/json", "application/octet-stream"
	if n := get(200, "", "entities?type=area&site=site_a&limit=500")["total"]; n != 4.0 {
		t.Errorf("%v rooms", n)
	}
	if v := get(200, "", "entities?limit=2"); len(v["items"].([]any)) != 2 || v["cursor"] == nil {
		t.Errorf("%v", v)
	}
	get(404, "not_found", "entities?site=site_b") // not shared
	get(404, "not_found", "entities/capture_none")
	get(404, "not_found", "attachments/capture_none/capture")

	made := t.attach(201, "", key+"a", `{"type":"capture","name":"A walk","attached_to":["ST-1"],"date":"2030-01-01","tags":["new-capture"],"attrs":{"session":"2030"},"reason":"a test"}`)
	id := made["entities"].([]any)[0].(map[string]any)["id"].(string)
	t.attach(201, "", key+"b", `{"type":"photo","attached_to":["`+id+`"]}`)
	if v := get(200, "", "entities/cp-1"); len(v["attachments"].([]any)) != 1 || v["related"].(map[string]any)["site_a"] == nil {
		t.Errorf("%v", v)
	}
	get(400, "invalid", "attachments/PH-1/capture")
	for _, how := range []string{"good", "unread", "part", "cut"} {
		t.f.reads["CP-1"] = how
		get(200, "", "attachments/"+id+"/capture")
	}
	t.f.reads["CP-1"] = "fail"
	get(500, "internal", "attachments/"+id+"/capture")
	if v := t.attach(409, "conflict", key+"a", `{"type":"capture","name":"Another","attached_to":["site_a"]}`); v["conflicts"].([]any)[0].(map[string]any)["code"] != "already_saved" {
		t.Errorf("%v", v)
	}
	for why, meta := range map[string]string{
		"a long name":       `{"type":"capture","attached_to":["site_a"],"name":"` + strings.Repeat("x", 201) + `"}`,
		"no such type":      `{"type":"walk","attached_to":["site_a"]}`,
		"an attribute":      `{"type":"capture","attached_to":["site_a"],"attrs":{"color":"red"}}`,
		"no such date":      `{"type":"capture","attached_to":["site_a"],"date":"yesterday"}`,
		"an empty tag":      `{"type":"capture","attached_to":["site_a"],"tags":[" "]}`,
		"in no house":       `{"type":"capture"}`,
		"in one not shared": `{"type":"capture","attached_to":["site_b"]}`,
	} {
		if v := t.attach(400, "invalid", key+"c", meta); len(v["errors"].([]any)) != 1 {
			t.Errorf("%s: %v", why, v)
		}
	}

	sum := sha256.Sum256([]byte("onetwo"))
	finish := func(parts int, sum string) string {
		return fmt.Sprintf(`{"parts":%d,"sha256":%q,"filename":"b.zip","meta":{"type":"capture","attached_to":["site_a"]}}`, parts, sum)
	}
	get(200, "", "uploads/"+key)
	t.ask(200, "", "PUT", "uploads/"+key+"/0", bin, "one")
	t.ask(400, "invalid", "PUT", "uploads/"+key+"/1", bin, "")
	t.ask(413, "too_large", "PUT", "uploads/"+key+"/1", bin, strings.Repeat("x", maxPart+1))
	t.ask(400, "invalid", "POST", "uploads/"+key, form, finish(2, hex.EncodeToString(sum[:])))
	t.ask(400, "invalid", "POST", "uploads/"+key, form, finish(257, hex.EncodeToString(sum[:])))
	t.ask(400, "invalid", "POST", "uploads/"+key, form, finish(1, "ab"))
	t.ask(200, "", "PUT", "uploads/"+key+"/1", bin, "two")
	if l := get(200, "", "uploads/"+key)["parts"].([]any); len(l) != 2 {
		t.Errorf("%v", l)
	}
	t.ask(201, "", "POST", "uploads/"+key, form, finish(2, hex.EncodeToString(sum[:])))
	t.ask(201, "", "POST", "uploads/"+key, form, finish(2, hex.EncodeToString(sum[:])))
	t.ask(200, "", "PUT", "uploads/"+key+"d/0", bin, "other")
	t.ask(400, "invalid", "POST", "uploads/"+key+"d", form, finish(1, hex.EncodeToString(sum[:])))
	if l := get(200, "", "uploads/"+key+"d")["parts"].([]any); len(l) != 0 {
		t.Errorf("%v", l)
	}

	t.f.viewer = true
	t.attach(403, "may_not_write", key+"e", `{}`)
	get(200, "", "entities")
	t.f.sites = 0
	get(403, "no_house", "entities")
	if len(t.f.faults) > 0 {
		t.Error(strings.Join(t.f.faults, "\n"))
	}
	if len(t.f.used) != len(t.f.api.ops) {
		t.Errorf("answered: %v", t.f.used)
	}
}

// What the catalog would refuse, or would not say, is found.
func TestFaultsAreFound(tt *testing.T) {
	t := tester{tt, newFakes()}
	n := 0
	found := func(what string) {
		t.Helper()
		if n++; len(t.f.faults) != n {
			t.Errorf("%s was not found: %d faults, not %d", what, len(t.f.faults), n)
		}
	}
	t.attach(400, "invalid", "room-capture.test.0001", `{"type":"capture","attached_to":["site_a"],"colour":"red"}`)
	found("a field that is not there")
	t.attach(400, "invalid", "short", `{"type":"capture","attached_to":["site_a"]}`)
	found("a short key")
	t.ask(400, "invalid", "PUT", "uploads/room-capture.test.0001/256", "application/octet-stream", "x")
	found("a part too many")
	t.ask(400, "invalid", "GET", "entities?house=site_a", "", "")
	found("a parameter that is not there")
	t.ask(404, "not_found", "GET", "types", "", "")
	found("a call that is not there")

	op := t.f.api.find(httptest.NewRequest(http.MethodGet, "/api/v1/uploads/room-capture.test.0001", nil))
	for body, ok := range map[string]bool{`{"parts":[{"part":0,"size":1}]}`: true, `{"parts":[{"part":0}]}`: false, `{"parts":[],"more":1}`: false, `{"parts":null}`: false} {
		if err := t.f.api.answer(op, 200, []byte(body)); (err == nil) != ok {
			t.Errorf("%s: %v", body, err)
		}
	}
	for kind, ok := range map[string]bool{"no_house": true, "may_not_write": false} {
		if err := t.f.api.answer(op, 403, []byte(`{"kind":"`+kind+`","message":"no"}`)); (err == nil) != ok {
			t.Errorf("%s: %v", kind, err)
		}
	}
	if t.f.api.answer(op, 404, []byte(`{"kind":"not_found","message":"no"}`)) == nil {
		t.Error("a status that is not there")
	}
}
