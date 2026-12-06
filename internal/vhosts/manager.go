package vhosts

import (
	"context"
	"errors"
	"sync"
	"time"
)

const (
	snapshotTTL          = 24 * time.Hour
	refreshRetryInterval = time.Minute
)

type Backend interface {
	ListVhosts(context.Context) ([]Site, error)
	VhostUsage(context.Context, func(Usage)) error
	ReadVhost(context.Context, string) (ConfigView, error)
	ToggleVhost(context.Context, string, bool) (ActionResult, error)
}
type Snapshot struct {
	Status    string           `json:"status"`
	Sites     []Site           `json:"sites"`
	Usage     map[string]Usage `json:"usage"`
	UpdatedAt *time.Time       `json:"updated_at"`
	Error     string           `json:"error,omitempty"`
}
type change struct {
	revision uint64
	enabled  bool
}
type Manager struct {
	mu              sync.RWMutex
	actions         sync.Mutex
	ctx             context.Context
	backend         Backend
	now             func() time.Time
	retryAt         time.Time
	snapshot        Snapshot
	revision        uint64
	catalogRevision uint64
	changes         map[string]change
	metadataAt      time.Time
	countMu         sync.Mutex
	countAt         time.Time
	countValue      int
	countErr        error
}

func NewManager(ctx context.Context, b Backend) *Manager {
	return &Manager{ctx: ctx, backend: b, now: time.Now, snapshot: Snapshot{Status: "idle", Sites: []Site{}, Usage: map[string]Usage{}}, changes: map[string]change{}}
}
func (m *Manager) Latest() Snapshot { m.mu.RLock(); defer m.mu.RUnlock(); return m.snapshot }

// EnsureFresh starts an expired or missing snapshot in the background. Readers
// share one scan, and failed scans wait before another automatic attempt.
func (m *Manager) EnsureFresh() Snapshot {
	m.mu.Lock()
	defer m.mu.Unlock()
	now := m.now()
	if !m.retryAt.IsZero() {
		if now.Before(m.retryAt) {
			return m.snapshot
		}
	} else if m.snapshot.UpdatedAt != nil && now.Sub(*m.snapshot.UpdatedAt) < snapshotTTL {
		return m.snapshot
	}
	return m.startRefreshLocked()
}

// Invalidate refreshes metadata without waiting for a potentially long disk
// usage scan. Older catalog responses cannot remove a newly created site.
func (m *Manager) Invalidate() {
	m.countMu.Lock()
	m.countAt = time.Time{}
	m.countMu.Unlock()
	m.mu.Lock()
	m.metadataAt = time.Time{}
	m.revision++
	revision := m.revision
	m.catalogRevision = revision
	m.mu.Unlock()
	func() {
		ctx, done := context.WithTimeout(m.ctx, 12*time.Second)
		defer done()
		sites, err := m.backend.ListVhosts(ctx)
		m.mu.Lock()
		defer m.mu.Unlock()
		if m.catalogRevision != revision {
			return
		}
		if err != nil {
			m.snapshot.Error = "站点信息刷新失败，请手动刷新：" + err.Error()
			return
		}
		for i := range sites {
			if c, ok := m.changes[sites[i].Name]; ok && c.revision > revision {
				sites[i].Enabled = c.enabled
				sites[i].Filename = sites[i].Name
				if !c.enabled {
					sites[i].Filename += ".disabled"
				}
			}
		}
		m.snapshot.Sites = sites
		m.metadataAt = time.Now()
		m.snapshot.Error = ""
		if m.snapshot.Status == "idle" || m.snapshot.Status == "failed" {
			m.snapshot.Status = "ready"
		}
	}()
}
func (m *Manager) Refresh() Snapshot {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.startRefreshLocked()
}

func (m *Manager) startRefreshLocked() Snapshot {
	if m.snapshot.Status == "loading" || m.snapshot.Status == "scanning" {
		return m.snapshot
	}
	m.snapshot.Status = "loading"
	m.snapshot.Error = ""
	revision := m.revision
	go m.refresh(revision)
	return m.snapshot
}
func (m *Manager) refresh(revision uint64) {
	ctx, cancel := context.WithTimeout(m.ctx, 5*time.Minute)
	defer cancel()
	sites, e := m.backend.ListVhosts(ctx)
	if e != nil {
		m.mu.Lock()
		m.snapshot.Status = "failed"
		m.snapshot.Error = e.Error()
		m.retryAt = m.now().Add(refreshRetryInterval)
		m.mu.Unlock()
		return
	}
	m.mu.Lock()
	for i := range sites {
		if c, ok := m.changes[sites[i].Name]; ok && c.revision > revision {
			sites[i].Enabled = c.enabled
			sites[i].Filename = sites[i].Name
			if !c.enabled {
				sites[i].Filename += ".disabled"
			}
		}
	}
	if m.catalogRevision <= revision {
		m.snapshot.Sites = sites
		m.metadataAt = time.Now()
	}
	m.snapshot.Status = "scanning"
	m.mu.Unlock()
	collected := map[string]Usage{}
	e = m.backend.VhostUsage(ctx, func(u Usage) {
		m.mu.Lock()
		defer m.mu.Unlock()
		collected[u.Path] = u
		next := make(map[string]Usage, len(m.snapshot.Usage)+1)
		for k, v := range m.snapshot.Usage {
			next[k] = v
		}
		next[u.Path] = u
		m.snapshot.Usage = next
	})
	m.mu.Lock()
	defer m.mu.Unlock()
	if e != nil {
		m.snapshot.Status = "failed"
		m.snapshot.Error = e.Error()
		m.retryAt = m.now().Add(refreshRetryInterval)
		return
	}
	now := m.now()
	m.snapshot.UpdatedAt = &now
	m.snapshot.Usage = collected
	m.snapshot.Status = "ready"
	m.retryAt = time.Time{}
}

// Count only reads metadata; sidebar counters must not start directory usage scans.
// Cache errors too, so multiple browsers cannot repeatedly launch failing helpers.
func (m *Manager) Count(parent context.Context) (int, error) {
	m.countMu.Lock()
	defer m.countMu.Unlock()
	if err := parent.Err(); err != nil {
		return 0, err
	}
	m.mu.RLock()
	count, fresh := len(m.snapshot.Sites), !m.metadataAt.IsZero() && time.Since(m.metadataAt) < 30*time.Second
	m.mu.RUnlock()
	if fresh {
		return count, nil
	}
	if !m.countAt.IsZero() && time.Since(m.countAt) < 30*time.Second {
		return m.countValue, m.countErr
	}
	ctx, cancel := context.WithTimeout(parent, 12*time.Second)
	defer cancel()
	sites, err := m.backend.ListVhosts(ctx)
	if parent.Err() != nil {
		return 0, parent.Err()
	}
	m.countValue, m.countErr, m.countAt = len(sites), err, time.Now()
	return m.countValue, m.countErr
}
func (m *Manager) Read(ctx context.Context, name string) (ConfigView, error) {
	if !ValidName(name) {
		return ConfigView{}, errors.New("配置文件名无效")
	}
	return m.backend.ReadVhost(ctx, name)
}
func (m *Manager) Toggle(name string, enabled bool) (ActionResult, error) {
	if !ValidName(name) {
		return ActionResult{}, errors.New("配置文件名无效")
	}
	if !m.actions.TryLock() {
		return ActionResult{}, errors.New("另一个站点操作正在执行，请稍后再试")
	}
	defer m.actions.Unlock()
	// A lost browser connection must not interrupt a rename/reload transaction.
	ctx, cancel := context.WithTimeout(m.ctx, 45*time.Second)
	defer cancel()
	result, e := m.backend.ToggleVhost(ctx, name, enabled)
	if e != nil {
		return result, e
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	m.revision++
	m.changes[name] = change{m.revision, enabled}
	sites := append([]Site{}, m.snapshot.Sites...)
	for i := range sites {
		if sites[i].Name == name {
			sites[i].Enabled = enabled
			sites[i].Filename = name
			if !enabled {
				sites[i].Filename += ".disabled"
			}
		}
	}
	m.snapshot.Sites = sites
	return result, nil
}
