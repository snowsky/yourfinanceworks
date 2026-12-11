import { useTranslation } from 'react-i18next';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';

interface InvestmentLoadErrorProps {
  message: string;
  retry?: () => void;
  isRetrying?: boolean;
}

export function InvestmentLoadError({ message, retry, isRetrying }: InvestmentLoadErrorProps) {
  const { t } = useTranslation();

  return (
    <div className="space-y-3">
      <Alert variant="destructive">
        <AlertDescription>{message}</AlertDescription>
      </Alert>
      {retry && (
        <Button variant="outline" onClick={retry} disabled={isRetrying}>
          {t('common.retry', 'Try again')}
        </Button>
      )}
    </div>
  );
}
