import { useEffect, useRef, useState } from 'react';
import { resolvePdfUrl, sanitizeExcerpt } from '../api/client.js';
import { API_BASE } from '../config.js';
import Badge, { UnitCode } from './Badge.jsx';
import Button from './Button.jsx';
import Icon from './Icon.jsx';
import MarkdownContent from './MarkdownContent.jsx';
const citationSource = (c) =>
  [c?.source_file || c?.doc, c?.page_number != null ? `p.${c.page_number}` : c?.page != null ? `p.${c.page}` : null, c?.section]
    .filter(Boolean)
    .join(' · ');

function resolveDocumentUrl(citation) {
  const path = resolvePdfUrl(citation?.document_url || citation?.url, citation?.source_file);
  if (!path) return null;
  if (/^https?:\/\//i.test(path)) return path;
  const baseOrigin = API_BASE.replace(/\/api\/?$/, '');
  return `${baseOrigin}${path.startsWith('/') ? '' : '/'}${path}`;
}

export default function DocumentViewerDrawer({
  citation,
  index,
  citations = [],
  threshold,
  onSelectCitation,
  onClose,
}) {
  const [excerptOpen, setExcerptOpen] = useState(true);
  const viewerRef = useRef(null);

  useEffect(() => {
    if (citation) viewerRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  }, [citation, index]);

  if (!citation) return null;

  const sim = citation.similarity ?? citation.similarity_score;
  const excerpt = sanitizeExcerpt(citation.content || citation.snippet || citation.text_snippet || citation.quote || '');
  const resolvedUrl = resolveDocumentUrl(citation);
  const isPdf = Boolean(resolvedUrl && /\.pdf(?:$|[?#])/i.test(resolvedUrl));
  const pageNum = citation.page_number ?? citation.page;
  const pdfHash = isPdf ? `#toolbar=1&navpanes=0${pageNum != null ? `&page=${pageNum}` : ''}` : '';
  const iframeSrc = isPdf ? `${resolvedUrl}${pdfHash}` : null;
  const total = citations.length || 1;
  const hasPrev = index > 1 && citations[index - 2];
  const hasNext = index < total && citations[index];

  return (
    <div ref={viewerRef} className="doc-viewer" data-selected-citation={index}>
      <div className="doc-viewer__header">
        <div className="row wrap gap-8">
          {citation.unit_code && <UnitCode code={citation.unit_code} />}
          {citation.section && <Badge tone="source">{citation.section}</Badge>}
          <span className="t-caption c-secondary doc-viewer__filename" title={citationSource(citation)}>
            {citation.source_file || citation.doc || 'Source Document'}
          </span>
        </div>

        <div className="row wrap gap-8">
          {total > 1 && onSelectCitation && (
            <div className="row gap-6" role="group" aria-label="Citation switcher">
              <button
                type="button"
                className="doc-viewer__nav"
                disabled={!hasPrev}
                onClick={() => hasPrev && onSelectCitation(citations[index - 2], index - 1)}
                aria-label="Previous citation"
              >
                <Icon name="chevronLeft" size={16} />
                Prev
              </button>
              <span className="doc-viewer__count t-caption t-mono c-secondary">
                {index} of {total}
              </span>
              <button
                type="button"
                className="doc-viewer__nav"
                disabled={!hasNext}
                onClick={() => hasNext && onSelectCitation(citations[index], index + 1)}
                aria-label="Next citation"
              >
                Next
                <Icon name="chevronRight" size={16} />
              </button>
            </div>
          )}
          {resolvedUrl && (
            <a
              className="doc-viewer__ext t-caption"
              href={resolvedUrl}
              target="_blank"
              rel="noreferrer"
            >
              Open in New Tab
            </a>
          )}
          {onClose && (
            <button
              type="button"
              className="doc-viewer__close"
              onClick={onClose}
              aria-label="Close document viewer"
              title="Close document viewer"
            >
              <Icon name="close" size={16} />
            </button>
          )}
        </div>
      </div>

      <div>
        <div className="row gap-8" style={{ justifyContent: 'space-between' }}>
          <div className="row gap-8">
            <span className="t-label">Source [{index}] Excerpt</span>
            {sim != null && (
              <span className="row gap-6 t-caption t-mono c-pass">
                <Icon name="gauge" size={16} />
                {sim.toFixed(2)}
                {threshold != null && ` / ${threshold.toFixed(2)}`}
              </span>
            )}
          </div>
          <Button variant="ghost" onClick={() => setExcerptOpen((v) => !v)}>
            {excerptOpen ? 'Hide excerpt' : 'Show excerpt'}
          </Button>
        </div>
        {excerptOpen && (
          <blockquote className="passage">
            <MarkdownContent text={excerpt} />
          </blockquote>
        )}
      </div>

      {isPdf ? (
        <iframe
          className="doc-viewer__frame"
          src={iframeSrc}
          title={citation.source_file || citation.doc || `Source ${index}`}
        />
      ) : (
        <div className="doc-viewer__text">
          {citation.unit_name && (
            <p className="t-label c-brand">
              {citation.unit_code} · {citation.unit_name}
            </p>
          )}
          <MarkdownContent text={excerpt} />
        </div>
      )}
    </div>
  );
}
