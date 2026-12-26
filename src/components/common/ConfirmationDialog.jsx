import { useEffect, useState } from 'react';
import { Loader2, X } from 'lucide-react';
import { cn } from '../../utils/formatters';

function ConfirmationDialogContent({
  title,
  description,
  confirmLabel,
  cancelLabel,
  variant,
  showCommentField,
  commentRequired,
  commentLabel,
  commentPlaceholder,
  loading,
  onConfirm,
  onCancel,
}) {
  const [comment, setComment] = useState('');
  const [validationError, setValidationError] = useState('');

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && !loading) {
        onCancel?.();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [loading, onCancel]);

  const handleSubmit = (e) => {
    e.preventDefault();
    if (commentRequired && !comment.trim()) {
      setValidationError('Please provide a reason or note before submitting.');
      return;
    }
    if (comment.trim().length > 500) {
      setValidationError('Comment cannot exceed 500 characters.');
      return;
    }
    setValidationError('');
    onConfirm?.(comment.trim());
  };

  const confirmBtnClass =
    variant === 'danger'
      ? 'bg-[#DC2626] hover:bg-red-700 text-white'
      : variant === 'warning'
        ? 'bg-[#F59E0B] hover:bg-amber-600 text-white'
        : 'bg-[#2563EB] hover:bg-[#1D4ED8] text-white';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
    >
      <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
        <div className="flex items-start justify-between border-b border-[#E2E8F0] px-5 py-4">
          <h2 id="confirm-dialog-title" className="text-base font-semibold text-[#0F172A]">
            {title}
          </h2>
          <button
            type="button"
            disabled={loading}
            onClick={onCancel}
            aria-label="Close dialog"
            className="rounded-md p-1 text-[#64748B] hover:bg-slate-100 hover:text-[#0F172A] disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-5 space-y-4">
          {description && (
            <p className="text-sm leading-relaxed text-[#64748B]">{description}</p>
          )}

          {showCommentField && (
            <div>
              <label
                htmlFor="confirm-dialog-comment"
                className="block text-xs font-medium text-[#0F172A]"
              >
                {commentLabel}
                {commentRequired && <span className="ml-1 text-[#DC2626]">*</span>}
              </label>
              <textarea
                id="confirm-dialog-comment"
                rows={3}
                disabled={loading}
                value={comment}
                onChange={(e) => {
                  setComment(e.target.value);
                  if (validationError) setValidationError('');
                }}
                placeholder={commentPlaceholder}
                className={cn(
                  'mt-1.5 w-full rounded-lg border px-3 py-2 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:outline-none focus:ring-2',
                  validationError
                    ? 'border-[#DC2626] focus:border-[#DC2626] focus:ring-red-500/15'
                    : 'border-[#E2E8F0] focus:border-[#2563EB] focus:ring-[#2563EB]/15'
                )}
              />
              {validationError && (
                <p className="mt-1 text-xs text-[#DC2626]">{validationError}</p>
              )}
            </div>
          )}

          <div className="flex items-center justify-end gap-2.5 pt-2">
            <button
              type="button"
              disabled={loading}
              onClick={onCancel}
              className="rounded-lg border border-[#E2E8F0] bg-white px-4 py-2 text-sm font-medium text-[#0F172A] hover:bg-slate-50 disabled:opacity-50"
            >
              {cancelLabel}
            </button>
            <button
              type="submit"
              disabled={loading}
              className={cn(
                'inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition-colors disabled:opacity-60',
                confirmBtnClass
              )}
            >
              {loading && <Loader2 className="h-4 w-4 animate-spin" />}
              {confirmLabel}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

export function ConfirmationDialog({
  open,
  title,
  description,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  variant = 'primary',
  showCommentField = true,
  commentRequired = false,
  commentLabel = 'Comment / Notes',
  commentPlaceholder = 'Add an optional note for the audit log...',
  loading = false,
  onConfirm,
  onCancel,
}) {
  if (!open) return null;
  return (
    <ConfirmationDialogContent
      title={title}
      description={description}
      confirmLabel={confirmLabel}
      cancelLabel={cancelLabel}
      variant={variant}
      showCommentField={showCommentField}
      commentRequired={commentRequired}
      commentLabel={commentLabel}
      commentPlaceholder={commentPlaceholder}
      loading={loading}
      onConfirm={onConfirm}
      onCancel={onCancel}
    />
  );
}
