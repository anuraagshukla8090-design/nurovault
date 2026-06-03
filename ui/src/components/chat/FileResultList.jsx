/**
 * FileResultList — compact inline file result cards
 * Renders matched files from a chat search result.
 */

const EXTENSION_ICONS = {
  pdf: '📄', txt: '📝', md: '📝', csv: '📊', xlsx: '📊', xls: '📊',
  py: '🐍', js: '⚡', ts: '⚡', jsx: '⚛', tsx: '⚛', json: '{}',
  html: '🌐', css: '🎨', png: '🖼', jpg: '🖼', jpeg: '🖼', gif: '🖼',
  mp4: '🎬', mp3: '🎵', zip: '📦', tar: '📦', docx: '📄', pptx: '📊',
  go: '🔵', rs: '🦀', java: '☕', cpp: '⚙', c: '⚙', default: '📁',
}

function getIcon(fileName) {
  const ext = fileName?.split('.').pop()?.toLowerCase() || 'default'
  return EXTENSION_ICONS[ext] || EXTENSION_ICONS.default
}

const SOURCE_COLORS = {
  semantic: '#7c3aed',
  keyword: '#0284c7',
  hybrid: '#059669',
  metadata: '#d97706',
}

export function FileResultList({ files = [] }) {
  if (!files.length) return null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', marginTop: 'var(--space-3)' }}>
      {files.map((file, i) => (
        <FileResultCard key={file.file_id + i} file={file} />
      ))}
    </div>
  )
}

function FileResultCard({ file }) {
  const sourceColor = SOURCE_COLORS[file.retrieval_source] || '#6b7280'
  const score = Math.round((file.score || 0) * 100)

  return (
    <div style={{
      background: 'var(--color-bg-surface)',
      border: '1px solid var(--color-border-subtle)',
      borderLeft: `3px solid ${sourceColor}`,
      borderRadius: 'var(--radius-md)',
      padding: 'var(--space-3) var(--space-4)',
      display: 'flex', flexDirection: 'column', gap: 'var(--space-1)',
      transition: 'border-color var(--transition-fast)',
    }}>
      {/* Header row */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', minWidth: 0 }}>
          <span style={{ fontSize: '1rem', flexShrink: 0 }}>{getIcon(file.file_name)}</span>
          <span style={{
            fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)',
            color: 'var(--color-text-primary)', whiteSpace: 'nowrap',
            overflow: 'hidden', textOverflow: 'ellipsis',
          }}>
            {file.file_name}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexShrink: 0 }}>
          <span style={{
            fontSize: 'var(--text-xs)', color: 'white',
            background: sourceColor, padding: '1px 6px',
            borderRadius: '999px', textTransform: 'capitalize',
          }}>
            {file.retrieval_source}
          </span>
          {score > 0 && (
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              {score}%
            </span>
          )}
        </div>
      </div>
      {/* Path */}
      {file.file_path && (
        <div style={{
          fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>
          {file.file_path}
        </div>
      )}
      {/* Snippet */}
      {file.snippet && (
        <div style={{
          fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)',
          lineHeight: 1.5, marginTop: 'var(--space-1)',
          display: '-webkit-box', WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical', overflow: 'hidden',
        }}>
          {file.snippet}
        </div>
      )}
    </div>
  )
}
