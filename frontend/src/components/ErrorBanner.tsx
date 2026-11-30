import { CloseIcon, WarningIcon } from "./Icons";

interface ErrorBannerProps {
  title: string;
  message: string;
  onDismiss?: () => void;
  onRetry?: () => void;
}

export default function ErrorBanner({ title, message, onDismiss, onRetry }: ErrorBannerProps) {
  return (
    <div className="banner error" role="alert">
      <WarningIcon size={20} />
      <p>
        <strong>{title}</strong> {message}
      </p>
      {onRetry && (
        <button className="btn ghost sm" onClick={onRetry}>
          Retry
        </button>
      )}
      {onDismiss && (
        <button className="icon-btn plain" onClick={onDismiss} aria-label="Dismiss">
          <CloseIcon />
        </button>
      )}
    </div>
  );
}
