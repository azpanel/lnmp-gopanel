package vhosts

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

type cacheBackend struct {
	testBackend
	sites      []Site
	listErr    error
	usageErr   error
	usageCalls atomic.Int32
	onUsage    func(context.Context, func(Usage)) error
}

func (b *cacheBackend) ListVhosts(context.Context) ([]Site, error) {
	b.calls.Add(1)
	return b.sites, b.listErr
}

func (b *cacheBackend) VhostUsage(ctx context.Context, report func(Usage)) error {
	b.usageCalls.Add(1)
	if b.onUsage != nil {
		return b.onUsage(ctx, report)
	}
	n := uint64(8192)
	report(Usage{Path: "/site", Bytes: &n})
	return b.usageErr
}

func cacheManager(t *testing.T, b Backend) (*Manager, *atomic.Int64) {
	t.Helper()
	clock := &atomic.Int64{}
	clock.Store(time.Now().UnixNano())
	m := NewManager(t.Context(), b)
	m.now = func() time.Time { return time.Unix(0, clock.Load()) }
	return m, clock
}

func waitSnapshot(t *testing.T, m *Manager, status string) Snapshot {
	t.Helper()
	deadline := time.Now().Add(3 * time.Second)
	for {
		s := m.Latest()
		if s.Status == status {
			return s
		}
		if time.Now().After(deadline) {
			t.Fatalf("expected %s, got %+v", status, s)
		}
		time.Sleep(time.Millisecond)
	}
}

func TestSnapshotCacheExpiresAfterOneDayAndSharesConcurrentReads(t *testing.T) {
	for _, empty := range []bool{false, true} {
		name := "sites"
		if empty {
			name = "empty"
		}
		t.Run(name, func(t *testing.T) {
			b := &cacheBackend{}
			if !empty {
				b.sites = []Site{{Name: "site.conf"}}
			}
			m, clock := cacheManager(t, b)
			if s := m.EnsureFresh(); s.Status != "loading" {
				t.Fatal("missing cache did not start a scan", s)
			}
			initial := waitSnapshot(t, m, "ready")
			if initial.UpdatedAt == nil || len(initial.Sites) != len(b.sites) {
				t.Fatal(initial)
			}
			clock.Add(int64(snapshotTTL - time.Nanosecond))
			for range 3 {
				if s := m.EnsureFresh(); s.Status != "ready" || !s.UpdatedAt.Equal(*initial.UpdatedAt) {
					t.Fatal("fresh cache was not reused", s)
				}
			}
			if b.calls.Load() != 1 || b.usageCalls.Load() != 1 {
				t.Fatal("fresh reads ran helpers")
			}
			clock.Add(1)
			if b.usageCalls.Load() != 1 {
				t.Fatal("unused cache refreshed without a page read")
			}
			var wg sync.WaitGroup
			for range 12 {
				wg.Go(func() { m.EnsureFresh() })
			}
			wg.Wait()
			next := waitSnapshot(t, m, "ready")
			if b.calls.Load() != 2 || b.usageCalls.Load() != 2 || !next.UpdatedAt.Equal(m.now()) {
				t.Fatal("expiry did not share one new scan", next, b.calls.Load(), b.usageCalls.Load())
			}
		})
	}
}

func TestMetadataUpdatesDoNotExtendSnapshotCache(t *testing.T) {
	b := &cacheBackend{sites: []Site{{Name: "site.conf", Enabled: true}}}
	m, clock := cacheManager(t, b)
	m.EnsureFresh()
	initial := waitSnapshot(t, m, "ready")
	clock.Add(int64(23 * time.Hour))
	m.Invalidate()
	if _, err := m.Toggle("site.conf", false); err != nil {
		t.Fatal(err)
	}
	if s := m.EnsureFresh(); !s.UpdatedAt.Equal(*initial.UpdatedAt) || s.Sites[0].Enabled || b.usageCalls.Load() != 1 {
		t.Fatal("metadata update changed full cache lifetime", s)
	}
	clock.Add(int64(time.Hour))
	m.EnsureFresh()
	waitSnapshot(t, m, "ready")
	if b.usageCalls.Load() != 2 {
		t.Fatal("metadata update postponed expiry")
	}
}

func TestSnapshotFailuresKeepDataAndRetryAfterOneMinute(t *testing.T) {
	for _, phase := range []string{"metadata", "usage"} {
		t.Run(phase, func(t *testing.T) {
			b := &cacheBackend{sites: []Site{{Name: "site.conf"}}}
			m, clock := cacheManager(t, b)
			m.EnsureFresh()
			initial := waitSnapshot(t, m, "ready")
			failure := errors.New("helper unavailable")
			if phase == "metadata" {
				b.listErr = failure
			} else {
				b.usageErr = failure
			}
			clock.Add(int64(snapshotTTL))
			m.EnsureFresh()
			failed := waitSnapshot(t, m, "failed")
			if failed.Error != failure.Error() || !failed.UpdatedAt.Equal(*initial.UpdatedAt) || len(failed.Sites) != 1 || failed.Usage["/site"].Bytes == nil {
				t.Fatal("failed refresh lost usable data or advanced timestamp", failed)
			}
			clock.Add(int64(refreshRetryInterval - time.Nanosecond))
			for range 12 {
				if s := m.EnsureFresh(); s.Status != "failed" {
					t.Fatal("retried before cooldown elapsed", s)
				}
			}
			if b.calls.Load() != 2 {
				t.Fatal("failure caused a retry storm", b.calls.Load())
			}
			b.listErr, b.usageErr = nil, nil
			clock.Add(1)
			m.EnsureFresh()
			recovered := waitSnapshot(t, m, "ready")
			if b.calls.Load() != 3 || recovered.Error != "" || !recovered.UpdatedAt.Equal(m.now()) {
				t.Fatal("cache did not recover", recovered)
			}
			m.EnsureFresh()
			if b.calls.Load() != 3 {
				t.Fatal("recovered cache was not reused")
			}
		})
	}
}

func TestManualSnapshotRefreshBypassesTTLAndFailureCooldown(t *testing.T) {
	b := &cacheBackend{listErr: errors.New("initial failure")}
	m, _ := cacheManager(t, b)
	m.EnsureFresh()
	if s := waitSnapshot(t, m, "failed"); s.UpdatedAt != nil {
		t.Fatal("initial failure cached as success", s)
	}
	m.EnsureFresh()
	if b.calls.Load() != 1 {
		t.Fatal("initial failure retried immediately")
	}
	b.listErr = nil
	m.Refresh()
	waitSnapshot(t, m, "ready")
	m.Refresh()
	waitSnapshot(t, m, "ready")
	if b.calls.Load() != 3 || b.usageCalls.Load() != 2 {
		t.Fatal("manual refresh did not bypass cache/cooldown")
	}
}

func TestFailedManualRefreshRetriesEvenWhenPreviousCacheIsFresh(t *testing.T) {
	b := &cacheBackend{}
	m, clock := cacheManager(t, b)
	m.EnsureFresh()
	initial := waitSnapshot(t, m, "ready")
	b.usageErr = errors.New("manual refresh failed")
	m.Refresh()
	waitSnapshot(t, m, "failed")
	clock.Add(int64(refreshRetryInterval))
	b.usageErr = nil
	m.EnsureFresh()
	recovered := waitSnapshot(t, m, "ready")
	if b.usageCalls.Load() != 3 || !recovered.UpdatedAt.After(*initial.UpdatedAt) {
		t.Fatal("fresh previous cache suppressed failure retry", recovered)
	}
}

func TestSnapshotRefreshKeepsOldUsageUntilNewResultsArrive(t *testing.T) {
	b := &cacheBackend{}
	m, _ := cacheManager(t, b)
	n := uint64(1024)
	m.snapshot.Usage = map[string]Usage{"/old": {Path: "/old", Bytes: &n}}
	started, release := make(chan struct{}), make(chan struct{})
	b.onUsage = func(ctx context.Context, report func(Usage)) error {
		close(started)
		select {
		case <-release:
		case <-ctx.Done():
			return ctx.Err()
		}
		next := uint64(8192)
		report(Usage{Path: "/new", Bytes: &next})
		return nil
	}
	m.Refresh()
	<-started
	during := m.Latest()
	if during.Status != "scanning" || during.Usage["/old"].Bytes == nil {
		t.Fatal("refresh cleared old usage while scanning", during)
	}
	// Manual and automatic requests both reuse the running scan.
	m.Refresh()
	m.EnsureFresh()
	close(release)
	finished := waitSnapshot(t, m, "ready")
	if len(finished.Usage) != 1 || finished.Usage["/new"].Bytes == nil || b.usageCalls.Load() != 1 {
		t.Fatal("successful refresh did not replace old usage", finished)
	}
	if len(during.Usage) != 1 || during.Usage["/old"].Bytes == nil {
		t.Fatal("published snapshot mutated during refresh", during)
	}
}

func TestSnapshotUsageFailureKeepsUnreportedCachedDirectories(t *testing.T) {
	b := &cacheBackend{usageErr: errors.New("scan interrupted")}
	m, _ := cacheManager(t, b)
	n := uint64(1024)
	m.snapshot.Usage = map[string]Usage{"/old": {Path: "/old", Bytes: &n}}
	m.Refresh()
	failed := waitSnapshot(t, m, "failed")
	if len(failed.Usage) != 2 || failed.Usage["/old"].Bytes == nil || failed.Usage["/site"].Bytes == nil || failed.UpdatedAt != nil {
		t.Fatal("interrupted scan lost old or partial results", failed)
	}
}
