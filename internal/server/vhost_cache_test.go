package server

import (
	"context"
	"net/http"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/azpanel/lnmp-gopanel/internal/auth"
	"github.com/azpanel/lnmp-gopanel/internal/vhosts"
)

type cacheVhostBackend struct {
	fakeVhostBackend
	scans   atomic.Int32
	started chan struct{}
	release chan struct{}
}

func (b *cacheVhostBackend) VhostUsage(ctx context.Context, report func(vhosts.Usage)) error {
	b.scans.Add(1)
	b.started <- struct{}{}
	select {
	case <-b.release:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

func TestVhostReadAutomaticallyRefreshesAndSharesCachedSnapshot(t *testing.T) {
	s, _ := testServer(t)
	b := &cacheVhostBackend{started: make(chan struct{}, 2), release: make(chan struct{})}
	s.Vhosts = vhosts.NewManager(t.Context(), b)
	h := s.Handler()
	if w := request(h, "GET", "/api/v1/vhosts", "", nil, "", ""); w.Code != 401 || s.Vhosts.Latest().Status != "idle" {
		t.Fatal("unauthenticated request triggered refresh", w.Code)
	}
	id, session := s.Sessions.Create()
	cookie := &http.Cookie{Name: auth.CookieName, Value: id}
	if w := request(h, "GET", "/api/v1/vhosts", "", cookie, "", ""); w.Code != 200 || !strings.Contains(w.Body.String(), `"status":"loading"`) || w.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("page read did not start background refresh", w.Code, w.Body.String())
	}
	select {
	case <-b.started:
	case <-time.After(3 * time.Second):
		t.Fatal("directory scan did not start")
	}
	for range 3 {
		if w := request(h, "GET", "/api/v1/vhosts", "", cookie, "", ""); w.Code != 200 || !strings.Contains(w.Body.String(), `"status":"scanning"`) {
			t.Fatal("page read did not return scan progress", w.Body.String())
		}
	}
	if w := request(h, "POST", "/api/v1/vhosts/refresh", "", cookie, session.CSRF, ""); w.Code != 202 || b.scans.Load() != 1 {
		t.Fatal("manual refresh duplicated active scan", w.Code, b.scans.Load())
	}
	close(b.release)
	deadline := time.Now().Add(3 * time.Second)
	for s.Vhosts.Latest().Status != "ready" {
		if time.Now().After(deadline) {
			t.Fatal("scan did not complete")
		}
		time.Sleep(time.Millisecond)
	}
	for range 3 {
		if w := request(h, "GET", "/api/v1/vhosts", "", cookie, "", ""); w.Code != 200 || !strings.Contains(w.Body.String(), `"status":"ready"`) || b.scans.Load() != 1 {
			t.Fatal("fresh snapshot was not reused", w.Body.String())
		}
	}
	if w := request(h, "POST", "/api/v1/vhosts/refresh", "", cookie, session.CSRF, ""); w.Code != 202 || !strings.Contains(w.Body.String(), `"status":"loading"`) {
		t.Fatal("manual refresh did not bypass fresh snapshot", w.Body.String())
	}
	select {
	case <-b.started:
	case <-time.After(3 * time.Second):
		t.Fatal("manual refresh did not start a new scan")
	}
}
