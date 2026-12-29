import React, { useState, useEffect, useRef } from 'react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Loader2, GitBranch, Download, CheckCircle, XCircle, Clock, AlertTriangle, RotateCcw, KeyRound } from 'lucide-react';
import { pluginApi, InstallJob } from '@/lib/api/plugins';
import { toast } from 'sonner';
import { useTranslation } from 'react-i18next';

interface InstallPluginModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onInstalled?: (pluginId: string) => void;
}

type ModalState = 'form' | 'installing' | 'done' | 'failed';

const StepIcon: React.FC<{ status: InstallJob['steps'][0]['status'] }> = ({ status }) => {
  switch (status) {
    case 'done':
      return <CheckCircle className="w-4 h-4 text-success shrink-0" />;
    case 'failed':
      return <XCircle className="w-4 h-4 text-destructive shrink-0" />;
    case 'running':
      return <Loader2 className="w-4 h-4 text-primary animate-spin shrink-0" />;
    default:
      return <Clock className="w-4 h-4 text-muted-foreground shrink-0" />;
  }
};

export const InstallPluginModal: React.FC<InstallPluginModalProps> = ({ open, onOpenChange, onInstalled }) => {
  const { t } = useTranslation();
  const [gitUrl, setGitUrl] = useState('');
  const [ref, setRef] = useState('main');
  const [githubToken, setGithubToken] = useState('');
  const [modalState, setModalState] = useState<ModalState>('form');
  const [job, setJob] = useState<InstallJob | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopPolling = () => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  useEffect(() => {
    if (!open) {
      stopPolling();
    }
    return () => stopPolling();
  }, [open]);

  const startPolling = (jobId: string) => {
    stopPolling();
    pollRef.current = setInterval(async () => {
      try {
        const updated = await pluginApi.getInstallStatus(jobId);
        setJob(updated);
        if (updated.status === 'done') {
          stopPolling();
          setModalState('done');
          if (updated.plugin_id) {
            onInstalled?.(updated.plugin_id);
          }
        } else if (updated.status === 'failed') {
          stopPolling();
          setModalState('failed');
        }
      } catch {
        // silently retry
      }
    }, 2000);
  };

  const handleInstall = async () => {
    if (!gitUrl.trim()) return;
    setSubmitting(true);
    try {
      const { job_id } = await pluginApi.installFromGit(gitUrl.trim(), ref.trim() || 'main', githubToken.trim() || undefined);
      setModalState('installing');
      // Fetch initial state immediately
      const initial = await pluginApi.getInstallStatus(job_id);
      setJob(initial);
      startPolling(job_id);
    } catch (err: any) {
      toast.error(err?.message ?? t('plugins.manage.install_failed'));
    } finally {
      setSubmitting(false);
    }
  };

  const handleClose = () => {
    stopPolling();
    setModalState('form');
    setJob(null);
    setGitUrl('');
    setRef('main');
    setGithubToken('');
    onOpenChange(false);
  };

  const handleReset = () => {
    stopPolling();
    setModalState('form');
    setJob(null);
  };

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Download className="w-5 h-5 text-primary" />
            {t('plugins.manage.install_title')}
          </DialogTitle>
          <DialogDescription>
            {t('plugins.manage.install_description')}
          </DialogDescription>
        </DialogHeader>

        {/* ── FORM ─────────────────────────────────────────────────── */}
        {modalState === 'form' && (
          <>
            <div className="space-y-4 py-2">
              <div className="space-y-1.5">
                <Label htmlFor="git-url">{t('plugins.manage.repo_url')}</Label>
                <Input
                  id="git-url"
                  placeholder="https://github.com/org/my-plugin"
                  value={gitUrl}
                  onChange={(e: React.ChangeEvent<HTMLInputElement>) => setGitUrl(e.target.value)}
                  onKeyDown={(e: React.KeyboardEvent<HTMLInputElement>) => e.key === 'Enter' && handleInstall()}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="git-ref" className="flex items-center gap-1.5">
                  <GitBranch className="w-3.5 h-3.5" />
                  {t('plugins.manage.branch')}
                </Label>
                <Input
                  id="git-ref"
                  placeholder="main"
                  value={ref}
                  onChange={e => setRef(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="github-token" className="flex items-center gap-1.5">
                  <KeyRound className="w-3.5 h-3.5" />
                  {t('plugins.manage.token')} <span className="text-muted-foreground font-normal">{t('plugins.manage.token_optional')}</span>
                </Label>
                <Input
                  id="github-token"
                  type="password"
                  placeholder="ghp_…"
                  value={githubToken}
                  onChange={e => setGithubToken(e.target.value)}
                  autoComplete="off"
                />
                <p className="text-xs text-muted-foreground">
                  {t('plugins.manage.token_hint')}
                </p>
              </div>

              <Alert className="border-warning/30 bg-warning/10">
                <AlertTriangle className="h-4 w-4 text-warning" />
                <AlertDescription className="text-warning text-sm">
                  <strong>{t('plugins.manage.restart_required')}</strong> {t('plugins.manage.restart_hint')}
                </AlertDescription>
              </Alert>
            </div>

            <DialogFooter>
              <Button variant="outline" onClick={handleClose}>{t('common.cancel')}</Button>
              <Button
                onClick={handleInstall}
                disabled={submitting || !gitUrl.trim()}
                className="bg-primary hover:bg-primary/90"
              >
                {submitting && <Loader2 className="w-4 h-4 mr-2 animate-spin" />}
                {t('plugins.manage.install')}
              </Button>
            </DialogFooter>
          </>
        )}

        {/* ── INSTALLING ───────────────────────────────────────────── */}
        {(modalState === 'installing' || modalState === 'done' || modalState === 'failed') && job && (
          <>
            <div className="py-2 space-y-3">
              {/* Status badge */}
              <div className="flex items-center gap-2">
                {modalState === 'installing' && (
                  <Badge className="bg-primary/10 text-primary border-primary/30">
                    <Loader2 className="w-3 h-3 mr-1 animate-spin" /> {t('plugins.manage.installing')}
                  </Badge>
                )}
                {modalState === 'done' && (
                  <Badge className="bg-success/10 text-success border-success/30">
                    <CheckCircle className="w-3 h-3 mr-1" /> {t('plugins.manage.installed')}
                  </Badge>
                )}
                {modalState === 'failed' && (
                  <Badge className="bg-destructive/10 text-destructive border-destructive/30">
                    <XCircle className="w-3 h-3 mr-1" /> {t('common.failed')}
                  </Badge>
                )}
                {job.plugin_id && (
                  <span className="text-sm text-muted-foreground font-mono">{job.plugin_id}</span>
                )}
              </div>

              {/* Steps */}
              <div className="rounded-md border bg-muted p-3 space-y-2">
                {job.steps.map((step, i) => (
                  <div key={i} className="flex items-start gap-2 text-sm">
                    <StepIcon status={step.status} />
                    <div className="flex-1">
                      <span className={step.status === 'pending' ? 'text-muted-foreground' : 'text-foreground'}>
                        {step.label}
                      </span>
                      {step.detail && (
                        <p className="text-xs text-muted-foreground mt-0.5">{step.detail}</p>
                      )}
                    </div>
                  </div>
                ))}
                {modalState === 'installing' && job.steps.length === 0 && (
                  <div className="flex items-center gap-2 text-sm text-muted-foreground">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    {t('plugins.manage.starting')}
                  </div>
                )}
              </div>

              {/* Error detail */}
              {modalState === 'failed' && job.error && (
                <Alert className="border-destructive/30 bg-destructive/10">
                  <XCircle className="h-4 w-4 text-destructive" />
                  <AlertDescription className="text-destructive text-sm">{job.error}</AlertDescription>
                </Alert>
              )}

              {/* Success note */}
              {modalState === 'done' && (
                <Alert className="border-primary/30 bg-primary/10">
                  <AlertTriangle className="h-4 w-4 text-primary" />
                  <AlertDescription className="text-primary text-sm">
                    <strong>{t('plugins.manage.restart_required')}</strong> {t('plugins.manage.restart_command')}{' '}
                    <code className="bg-primary/10 px-1 rounded">docker-compose restart</code>
                  </AlertDescription>
                </Alert>
              )}
            </div>

            <DialogFooter>
              {modalState === 'failed' && (
                <Button variant="outline" onClick={handleReset} className="mr-auto">
                  <RotateCcw className="w-4 h-4 mr-1" /> {t('common.retry')}
                </Button>
              )}
              <Button variant={modalState === 'done' ? 'default' : 'outline'} onClick={handleClose}>
                {modalState === 'done' ? t('common.done') : t('common.close')}
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
};
