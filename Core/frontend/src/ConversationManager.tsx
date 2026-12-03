import { useCallback, useEffect, useState } from 'react';
import { api, type Conversation } from './api';
import { Icon } from './Icon';
import { Sheet } from './components/Sheet';

type Props = {
  open: boolean;
  activeId: string | null;
  onClose: () => void;
  onActivate: (id: string) => void;
  onChanged?: () => void;
};

/** Core-backed conversation history: search, continue, rename, archive, restore, delete. */
export function ConversationManager({ open, activeId, onClose, onActivate, onChanged }: Props) {
  const [items, setItems] = useState<Conversation[]>([]);
  const [query, setQuery] = useState('');
  const [archived, setArchived] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<Conversation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const { conversations } = await api.conversations(query, archived);
      setItems(conversations);
      setError('');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'بارگذاری گفتگوها شکست خورد');
    }
  }, [query, archived]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await action();
      await load();
      onChanged?.();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'عملیات شکست خورد');
    } finally {
      setBusy(false);
    }
  };

  const activate = (id: string) => {
    void run(async () => {
      await api.activateConversation(id);
      onActivate(id);
      onClose();
    });
  };

  const saveRename = (id: string) => {
    const title = draft.trim();
    if (!title) return;
    void run(async () => {
      await api.renameConversation(id, title);
      setEditing(null);
      setDraft('');
    });
  };

  const confirmDelete = (conversation: Conversation) => {
    void run(async () => {
      await api.deleteConversation(conversation.id);
      setDeleteTarget(null);
      if (activeId === conversation.id) onActivate('');
      if (activeId === conversation.id) onClose();
    });
  };

  return (
    <Sheet
      open={open}
      title="مدیریت گفتگوها"
      eyebrow="تاریخچهٔ پایدار"
      description="همهٔ گفتگوها در Core ذخیرهاند و پس از هر بار راهاندازی در دسترساند."
      onClose={onClose}
      wide
    >
      {deleteTarget ? (
        <div className="conversation-confirm">
          <p>
            حذف <strong dir="auto">{deleteTarget.title}</strong> و تمام پیامهای آن دائمی است.
          </p>
          <div className="conversation-actions">
            <button type="button" className="button button-quiet" onClick={() => setDeleteTarget(null)}>
              لغو
            </button>
            <button
              type="button"
              className="button button-danger-quiet"
              disabled={busy}
              onClick={() => void confirmDelete(deleteTarget)}
            >
              حذف تأییدشد
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="conversation-manager-tools">
            <label className="conversation-manager-search">
              <Icon name="search" size={16} />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="جستجوی عنوان گفتگو"
                aria-label="جستجوی عنوان گفتگو"
              />
            </label>
            <button
              type="button"
              className="button button-quiet button-compact"
              onClick={() => setArchived((value) => !value)}
            >
              {archived ? 'گفتگوهای فعال' : 'آرشیوشدهها'}
            </button>
          </div>

          {error && <p className="conversation-manager-error" role="alert">{error}</p>}

          <div className="conversation-manager-list">
            {items.length === 0 && (
              <p className="empty-panel">گفتگویی با این مشخصات یافت نشد.</p>
            )}
            {items.map((conversation) => (
              <div
                className={`conversation-manager-row${conversation.id === activeId ? ' is-active' : ''}`}
                key={conversation.id}
              >
                {editing === conversation.id ? (
                  <div className="conversation-manager-rename">
                    <input
                      value={draft}
                      onChange={(event) => setDraft(event.target.value)}
                      aria-label="عنوان جدید گفتگو"
                      maxLength={120}
                    />
                    <button type="button" className="button button-primary button-compact" disabled={busy} onClick={() => saveRename(conversation.id)}>
                      ذخیره
                    </button>
                    <button type="button" className="button button-quiet button-compact" onClick={() => setEditing(null)}>
                      لغو
                    </button>
                  </div>
                ) : (
                  <>
                    <button type="button" className="conversation-manager-title" onClick={() => activate(conversation.id)} disabled={busy}>
                      <span dir="auto">{conversation.title}</span>
                      <small>{new Date(conversation.updated_at).toLocaleString('fa-IR')}</small>
                    </button>
                    <div className="conversation-manager-actions">
                      <button type="button" className="icon-button" aria-label="ادامهٔ گفتگو" title="ادامهٔ گفتگو" disabled={busy} onClick={() => activate(conversation.id)}>
                        <Icon name="arrow" size={16} />
                      </button>
                      <button
                        type="button"
                        className="icon-button"
                        aria-label="تغییر نام"
                        title="تغییر نام"
                        disabled={busy}
                        onClick={() => { setEditing(conversation.id); setDraft(conversation.title); }}
                      >
                        <Icon name="settings" size={16} />
                      </button>
                      <button
                        type="button"
                        className="icon-button"
                        aria-label={conversation.archived ? 'بازگردانی' : 'آرشیو'}
                        title={conversation.archived ? 'بازگردانی' : 'آرشیو'}
                        disabled={busy}
                        onClick={() => void run(async () => {
                          if (conversation.archived) await api.restoreConversation(conversation.id);
                          else await api.archiveConversation(conversation.id);
                        })}
                      >
                        <Icon name={conversation.archived ? 'refresh' : 'eye'} size={16} />
                      </button>
                      <button type="button" className="icon-button" aria-label="حذف گفتگو" title="حذف گفتگو" disabled={busy} onClick={() => setDeleteTarget(conversation)}>
                        <Icon name="trash" size={16} />
                      </button>
                    </div>
                  </>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </Sheet>
  );
}
