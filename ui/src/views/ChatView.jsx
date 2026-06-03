/**
 * ChatView — Conversational workspace interface.
 *
 * Features:
 *   - Full-height message thread with sticky input bar
 *   - Keyboard shortcut Ctrl+K / ⌘K to focus input
 *   - Slash-command hint strip
 *   - Animated thinking indicator
 *   - Action preview cards with confirm/dismiss
 *   - Intent badge on each assistant response
 */

import { useState, useRef, useEffect, useCallback } from 'react'
import { useParams } from 'react-router-dom'
import { useChat } from '../hooks/useChat.js'
import { MessageBubble, ThinkingBubble } from '../components/chat/MessageBubble.jsx'

const EXAMPLE_QUERIES = [
  { icon: '🔍', text: 'find auth-related files' },
  { icon: '📂', text: 'show duplicate screenshots' },
  { icon: '✏️', text: 'rename inconsistent files' },
  { icon: '⬡', text: 'show semantic groups' },
  { icon: '📄', text: 'organize bank statements' },
]

export function ChatView() {
  const { workspaceId } = useParams()
  const { chatHistory, sendMessage, clearHistory, isThinking, sessionId } = useChat(workspaceId)
  const [input, setInput] = useState('')
  const inputRef = useRef(null)
  const threadRef = useRef(null)

  // Auto-scroll to bottom on new messages
  useEffect(() => {
    if (threadRef.current) {
      threadRef.current.scrollTop = threadRef.current.scrollHeight
    }
  }, [chatHistory, isThinking])

  // Ctrl+K / ⌘K to focus input
  useEffect(() => {
    const handler = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault()
        inputRef.current?.focus()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [])

  const handleSend = useCallback(() => {
    const msg = input.trim()
    if (!msg || isThinking) return
    setInput('')
    sendMessage(msg)
  }, [input, isThinking, sendMessage])

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const handleExample = (text) => {
    setInput(text)
    inputRef.current?.focus()
  }

  const isEmpty = chatHistory.length === 0

  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      height: '100%',
      position: 'relative',
      overflow: 'hidden',
    }}>
      {/* ── Header ───────────────────────────────────────────────── */}
      <div style={{
        padding: 'var(--space-4) var(--space-8)',
        borderBottom: '1px solid var(--color-border-subtle)',
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        background: 'var(--color-bg-base)',
        flexShrink: 0,
      }}>
        <div>
          <h1 style={{
            fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-bold)',
            color: 'var(--color-text-primary)', margin: 0, lineHeight: 1.2,
          }}>
            💬 Workspace Chat
          </h1>
          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', margin: 0, marginTop: 2 }}>
            Ask questions, find files, preview workspace actions
          </p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
          {sessionId && (
            <span style={{
              fontSize: '10px', color: 'var(--color-text-muted)',
              background: 'var(--color-bg-surface)',
              border: '1px solid var(--color-border-subtle)',
              padding: '2px 8px', borderRadius: '999px',
            }}>
              Session {sessionId.slice(0, 8)}…
            </span>
          )}
          {chatHistory.length > 0 && (
            <button
              id="chat-clear-history"
              onClick={clearHistory}
              style={{
                background: 'transparent', border: '1px solid var(--color-border-subtle)',
                color: 'var(--color-text-muted)', borderRadius: 'var(--radius-md)',
                padding: 'var(--space-1) var(--space-3)', fontSize: 'var(--text-xs)',
                cursor: 'pointer', transition: 'all var(--transition-fast)',
              }}
            >
              Clear
            </button>
          )}
        </div>
      </div>

      {/* ── Message thread ────────────────────────────────────────── */}
      <div
        ref={threadRef}
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: 'var(--space-6) var(--space-8)',
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        {isEmpty ? (
          <EmptyState onExample={handleExample} />
        ) : (
          <>
            {chatHistory.map(turn => (
              <MessageBubble key={turn.id} turn={turn} />
            ))}
            {isThinking && <ThinkingBubble />}
          </>
        )}
      </div>

      {/* ── Input bar ─────────────────────────────────────────────── */}
      <div style={{
        borderTop: '1px solid var(--color-border-subtle)',
        padding: 'var(--space-4) var(--space-8)',
        background: 'var(--color-bg-base)',
        flexShrink: 0,
      }}>
        {/* Slash command hints */}
        <div style={{
          display: 'flex', gap: 'var(--space-2)', marginBottom: 'var(--space-3)',
          flexWrap: 'wrap',
        }}>
          {EXAMPLE_QUERIES.map(({ icon, text }) => (
            <button
              key={text}
              onClick={() => handleExample(text)}
              style={{
                fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)',
                background: 'var(--color-bg-surface)',
                border: '1px solid var(--color-border-subtle)',
                borderRadius: '999px', padding: '3px 10px',
                cursor: 'pointer', transition: 'all var(--transition-fast)',
                display: 'flex', alignItems: 'center', gap: '4px',
              }}
            >
              {icon} {text}
            </button>
          ))}
        </div>

        {/* Input row */}
        <div style={{
          display: 'flex', gap: 'var(--space-3)', alignItems: 'flex-end',
        }}>
          <div style={{
            flex: 1, position: 'relative',
            background: 'var(--color-bg-surface)',
            border: '1px solid var(--color-border-subtle)',
            borderRadius: 'var(--radius-lg)',
            display: 'flex', alignItems: 'center',
            transition: 'border-color var(--transition-fast)',
          }}
            onFocus={e => e.currentTarget.style.borderColor = 'var(--color-accent)'}
            onBlur={e => e.currentTarget.style.borderColor = 'var(--color-border-subtle)'}
          >
            <textarea
              id="chat-input"
              ref={inputRef}
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="Ask anything about your workspace…  (Enter to send, Shift+Enter for newline)"
              rows={1}
              disabled={isThinking}
              style={{
                flex: 1, background: 'transparent', border: 'none', outline: 'none',
                resize: 'none', padding: 'var(--space-3) var(--space-4)',
                fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)',
                lineHeight: 1.5, fontFamily: 'inherit',
                maxHeight: '120px', overflowY: 'auto',
              }}
            />
            <div style={{
              padding: '0 var(--space-3)',
              fontSize: '10px', color: 'var(--color-text-muted)',
              flexShrink: 0,
            }}>
              {navigator.platform?.includes('Mac') ? '⌘K' : 'Ctrl+K'}
            </div>
          </div>

          <button
            id="chat-send-button"
            onClick={handleSend}
            disabled={!input.trim() || isThinking}
            style={{
              width: 42, height: 42, borderRadius: 'var(--radius-lg)',
              background: (!input.trim() || isThinking) ? 'var(--color-bg-surface)' : 'var(--color-accent)',
              border: '1px solid var(--color-border-subtle)',
              color: (!input.trim() || isThinking) ? 'var(--color-text-muted)' : 'white',
              cursor: (!input.trim() || isThinking) ? 'not-allowed' : 'pointer',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              fontSize: '1.1rem', flexShrink: 0,
              transition: 'all var(--transition-fast)',
            }}
          >
            {isThinking ? '⏳' : '↑'}
          </button>
        </div>
      </div>

      <style>{`
        @keyframes fadeSlideUp {
          from { opacity: 0; transform: translateY(8px); }
          to   { opacity: 1; transform: translateY(0); }
        }
        @keyframes bounce {
          0%, 80%, 100% { transform: translateY(0); }
          40% { transform: translateY(-6px); }
        }
      `}</style>
    </div>
  )
}

// ── Empty state ────────────────────────────────────────────────────────────

function EmptyState({ onExample }) {
  return (
    <div style={{
      flex: 1, display: 'flex', flexDirection: 'column',
      alignItems: 'center', justifyContent: 'center',
      gap: 'var(--space-6)', textAlign: 'center',
      padding: 'var(--space-8)',
    }}>
      <div style={{
        width: 72, height: 72, borderRadius: '50%',
        background: 'linear-gradient(135deg, var(--color-accent), #06b6d4)',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        fontSize: '2rem',
        boxShadow: '0 0 40px rgba(124,58,237,0.3)',
        animation: 'pulse 3s ease infinite',
      }}>
        ⬡
      </div>

      <div>
        <h2 style={{
          fontSize: 'var(--text-xl)', fontWeight: 'var(--weight-bold)',
          color: 'var(--color-text-primary)', margin: '0 0 var(--space-2)',
        }}>
          Ask your workspace anything
        </h2>
        <p style={{
          fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)',
          maxWidth: 420, lineHeight: 1.6,
        }}>
          Search for files, find duplicates, preview organization actions, and rename files —
          all without leaving the chat.
        </p>
      </div>

      <div style={{
        display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))',
        gap: 'var(--space-3)', width: '100%', maxWidth: 600,
      }}>
        {EXAMPLE_QUERIES.map(({ icon, text }) => (
          <button
            key={text}
            onClick={() => onExample(text)}
            style={{
              background: 'var(--color-bg-surface)',
              border: '1px solid var(--color-border-subtle)',
              borderRadius: 'var(--radius-md)',
              padding: 'var(--space-3) var(--space-4)',
              textAlign: 'left', cursor: 'pointer',
              transition: 'all var(--transition-fast)',
              display: 'flex', alignItems: 'center', gap: 'var(--space-2)',
              fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)',
            }}
            onMouseEnter={e => {
              e.currentTarget.style.borderColor = 'var(--color-accent)'
              e.currentTarget.style.color = 'var(--color-text-primary)'
              e.currentTarget.style.background = 'var(--color-accent-glow)'
            }}
            onMouseLeave={e => {
              e.currentTarget.style.borderColor = 'var(--color-border-subtle)'
              e.currentTarget.style.color = 'var(--color-text-secondary)'
              e.currentTarget.style.background = 'var(--color-bg-surface)'
            }}
          >
            <span style={{ fontSize: '1rem' }}>{icon}</span>
            <span>{text}</span>
          </button>
        ))}
      </div>

      <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
        Tip: Press <kbd style={{ background: 'var(--color-bg-surface)', border: '1px solid var(--color-border-subtle)', borderRadius: 4, padding: '1px 5px', fontFamily: 'monospace' }}>Ctrl+K</kbd> to focus the input from anywhere
      </p>
    </div>
  )
}
