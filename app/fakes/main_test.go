package main

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"regexp"
	"strings"
	"sync"
	"testing"

	"github.com/R167/iap/iapclient"
)

type memory struct {
	mu sync.Mutex
	m  map[string]string
}

func (*memory) Name() string             { return "memory" }
func (*memory) Location(a string) string { return a }
func (s *memory) Save(_ context.Context, a string, c iapclient.Secret) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.m[a] = c.Reveal()
	return nil
}
func (s *memory) Load(_ context.Context, a string) (iapclient.Secret, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if v, ok := s.m[a]; ok {
		return iapclient.NewSecret(v), nil
	}
	return iapclient.Secret{}, iapclient.ErrNoCredential
}
func (s *memory) Exists(_ context.Context, a string) (bool, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	_, ok := s.m[a]
	return ok, nil
}
func (s *memory) Delete(_ context.Context, a string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.m, a)
	return nil
}

type inProcess struct{ h http.Handler }

func (t inProcess) RoundTrip(r *http.Request) (*http.Response, error) {
	w := httptest.NewRecorder()
	if r.Body == nil {
		r.Body = http.NoBody
	}
	t.h.ServeHTTP(w, r)
	resp := w.Result()
	resp.Request = r
	return resp, nil
}

// The stand-in speaks the protocol the real client does, both ways of signing in.
func TestRealClientSignsIn(t *testing.T) {
	for _, headless := range []bool{false, true} {
		f := newFakes()
		base := &http.Client{Transport: inProcess{f}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
		c, err := iapclient.New(iapclient.Config{Issuer: "https://access.iap.localhost", Dir: t.TempDir(), Store: &memory{m: map[string]string{}}, HTTPClient: base, Program: "room-capture"})
		if err != nil {
			t.Fatal(err)
		}
		register := func(raw string) *http.Response {
			u, _ := url.Parse(raw)
			page, err := base.Get(raw)
			if err != nil || page.StatusCode != 200 {
				t.Fatalf("%v %v", page, err)
			}
			req, _ := http.NewRequest("POST", "https://access.iap.localhost/agents/authorize", strings.NewReader(u.RawQuery))
			req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
			req.Header.Set("Origin", "https://access.iap.localhost")
			resp, err := base.Do(req)
			if err != nil {
				t.Fatal(err)
			}
			return resp
		}
		prompt := &strings.Builder{}
		opts := iapclient.LoginOptions{Machine: "iphone", Headless: headless, Prompt: prompt,
			OpenBrowser: func(_ context.Context, raw string) error {
				resp := register(raw)
				go func() {
					if r, err := http.Get(resp.Header.Get("Location")); err == nil {
						r.Body.Close()
					}
				}()
				return nil
			},
			ReadCode: func() (string, error) {
				b, _ := io.ReadAll(register(regexp.MustCompile(`https://\S+`).FindString(prompt.String())).Body)
				return regexp.MustCompile(`id="login-code">([^<]+)<`).FindStringSubmatch(string(b))[1], nil
			}}
		reg, err := c.Login(t.Context(), opts)
		if err != nil || reg.Account != "agent:user:you@example.com:iphone:room-capture" {
			t.Fatalf("%+v %v", reg, err)
		}
		hc, err := c.HTTPClient("app")
		if err != nil {
			t.Fatal(err)
		}
		hc.Transport.(*iapclient.Transport).Base = inProcess{f}
		resp, err := hc.Get("https://catalog.iap.localhost/api/v1/entities?type=site")
		if err != nil || resp.StatusCode != 200 {
			t.Fatalf("%v %v", resp, err)
		}
		src, _ := c.TokenSource("other")
		f.allow = false
		var no *iapclient.ForbiddenError
		if _, err := src.Token(t.Context(), "catalog.iap.localhost"); !errors.As(err, &no) {
			t.Errorf("%v", err)
		}
		f.allow, f.regs[0].revoked = true, true
		if _, err := src.Token(t.Context(), "catalog.iap.localhost"); !errors.Is(err, iapclient.ErrInvalidGrant) {
			t.Errorf("%v", err)
		}
	}
}
