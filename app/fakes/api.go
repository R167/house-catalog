package main

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"mime"
	"mime/multipart"
	"net/http"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/google/jsonschema-go/jsonschema"
)

// openapi.json is the catalog's own description of the calls that the app makes. ../catalog-api.sh copies it.
//
//go:embed openapi.json
var document []byte

type media struct{ Schema map[string]any }

type operation struct {
	OperationID string
	Parameters  []struct {
		Name, In string
		Schema   map[string]any
	}
	RequestBody *struct{ Content map[string]media }
	Responses   map[string]struct {
		Description string
		Content     map[string]media
	}
}

// api says of a request and of an answer whether they are as in openapi.json. A fakes is asked with its lock held.
type api struct {
	mux   *http.ServeMux
	ops   map[string]*operation // by the pattern in mux
	defs  map[string]any
	ready map[string]*jsonschema.Resolved
}

func newAPI() *api {
	var d struct {
		Servers    []struct{ URL string }
		Paths      map[string]map[string]*operation
		Components struct{ Schemas map[string]map[string]any }
	}
	// A schema by itself has its definitions elsewhere than the document.
	if err := json.Unmarshal(bytes.ReplaceAll(document, []byte("#/components/schemas/"), []byte("#/$defs/")), &d); err != nil {
		panic(err)
	}
	a := &api{mux: http.NewServeMux(), ops: map[string]*operation{}, defs: map[string]any{}, ready: map[string]*jsonschema.Resolved{}}
	for path, item := range d.Paths {
		for method, op := range item {
			pattern := strings.ToUpper(method) + " " + d.Servers[0].URL + path
			a.ops[pattern] = op
			a.mux.Handle(pattern, http.NotFoundHandler())
		}
	}
	for name, def := range d.Components.Schemas {
		if def["properties"] != nil { // the stand-in answers with nothing that the catalog does not have
			def["additionalProperties"] = false
		}
		a.defs[name] = def
	}
	return a
}

// find is the call that r is, with the values in its path set, or nil.
func (a *api) find(r *http.Request) *operation {
	_, pattern := a.mux.Handler(r)
	op := a.ops[pattern]
	if op != nil {
		names, values := strings.Split(pattern[strings.Index(pattern, "/"):], "/"), strings.Split(r.URL.Path, "/")
		for i, n := range names {
			if strings.HasPrefix(n, "{") {
				r.SetPathValue(strings.Trim(n, "{}"), values[i])
			}
		}
	}
	return op
}

func (a *api) check(schema map[string]any, v any) error {
	key, _ := json.Marshal(schema)
	r := a.ready[string(key)]
	if r == nil {
		whole := maps.Clone(schema)
		whole["$defs"] = a.defs
		raw, _ := json.Marshal(whole)
		var s jsonschema.Schema
		err := json.Unmarshal(raw, &s)
		if err == nil {
			r, err = s.Resolve(nil)
		}
		if err != nil {
			return err
		}
		a.ready[string(key)] = r
	}
	return r.Validate(v)
}

func (a *api) checkJSON(schema map[string]any, raw []byte) error {
	var v any
	if err := json.Unmarshal(raw, &v); err != nil {
		return err
	}
	return a.check(schema, v)
}

// request is what the catalog would refuse in r, or would not look at.
func (a *api) request(op *operation, r *http.Request, body []byte) error {
	query := r.URL.Query()
	for _, p := range op.Parameters {
		s := map[string]string{"path": r.PathValue(p.Name), "query": query.Get(p.Name), "header": r.Header.Get(p.Name)}[p.In]
		query.Del(p.Name)
		var v any = s
		switch p.Schema["type"] {
		case "integer":
			if n, err := strconv.Atoi(s); err == nil {
				v = n
			}
		case "boolean":
			if b, err := strconv.ParseBool(s); err == nil {
				v = b
			}
		case "array":
			l := []any{}
			for _, x := range strings.Split(s, ",") {
				l = append(l, x)
			}
			v = l
		}
		if s != "" {
			if err := a.check(p.Schema, v); err != nil {
				return fmt.Errorf("%s: %w", p.Name, err)
			}
		}
	}
	for name := range query {
		return fmt.Errorf("there is no parameter %s", name)
	}
	if op.RequestBody == nil {
		if len(body) > 0 {
			return fmt.Errorf("it takes no body")
		}
		return nil
	}
	kind, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	m, ok := op.RequestBody.Content[kind]
	switch {
	case !ok:
		return fmt.Errorf("the content type is %q", kind)
	case kind == "application/json":
		return a.checkJSON(m.Schema, body)
	case kind == "multipart/form-data":
		f, err := form(r, body)
		if err != nil {
			return err
		}
		props := m.Schema["properties"].(map[string]any)
		for _, name := range slices.Concat(slices.Collect(maps.Keys(f.Value)), slices.Collect(maps.Keys(f.File))) {
			if props[name] == nil {
				return fmt.Errorf("the form has no part %q", name)
			}
		}
		if f.File["file"] == nil {
			return fmt.Errorf(`there is no "file" part`)
		}
		if meta := f.Value["meta"]; meta != nil {
			return a.checkJSON(props["meta"].(map[string]any), []byte(meta[0]))
		}
	}
	return nil
}

func form(r *http.Request, body []byte) (*multipart.Form, error) {
	_, p, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil {
		return nil, err
	}
	return multipart.NewReader(bytes.NewReader(body), p["boundary"]).ReadForm(1 << 30)
}

func content(f *multipart.Form) (*multipart.FileHeader, []byte, error) {
	h := f.File["file"][0]
	o, err := h.Open()
	if err != nil {
		return nil, nil, err
	}
	defer o.Close()
	b, err := io.ReadAll(o)
	return h, b, err
}

var kinds = regexp.MustCompile(`\(kind: (.*)\)`)

// answer is what the catalog would not answer so.
func (a *api) answer(op *operation, status int, body []byte) error {
	reply, ok := op.Responses[strconv.Itoa(status)]
	if !ok {
		return fmt.Errorf("it never answers %d", status)
	}
	if err := a.checkJSON(reply.Content["application/json"].Schema, body); err != nil || status < 400 {
		return err
	}
	var e struct{ Kind string }
	_ = json.Unmarshal(body, &e)
	if k := kinds.FindStringSubmatch(reply.Description); k == nil || !slices.Contains(strings.Split(k[1], ", "), e.Kind) {
		return fmt.Errorf("it does not refuse with %d and %q", status, e.Kind)
	}
	return nil
}
