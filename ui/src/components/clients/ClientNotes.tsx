import { useState, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { crmApi, ClientNote, getErrorMessage } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { ProfessionalTextarea } from "@/components/ui/professional-textarea";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { Loader2, Edit, Save, X, Trash2, Plus, Sparkles } from "lucide-react";
import { toast } from "sonner";
import { ProfessionalCard, ProfessionalCardContent, ProfessionalCardHeader, ProfessionalCardTitle } from "@/components/ui/professional-card";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { useTranslation } from 'react-i18next';
import { getCurrentUser } from "@/utils/auth";

interface ClientNotesProps {
  clientId: number;
  onDirtyChange?: (dirty: boolean) => void;
}

export function ClientNotes({ clientId, onDirtyChange }: ClientNotesProps) {
  const currentUser = getCurrentUser();
  // Mirrors the API: only a note's author or an admin may edit or delete it.
  const canManage = (note: ClientNote) =>
    !!currentUser &&
    (note.user_id === currentUser.id || currentUser.role === "admin" || !!currentUser.is_superuser);
  const queryClient = useQueryClient();
  const [newNote, setNewNote] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [editingNoteId, setEditingNoteId] = useState<number | null>(null);
  const [editingText, setEditingText] = useState("");
  const [updating, setUpdating] = useState(false);
  const [noteToDelete, setNoteToDelete] = useState<ClientNote | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [summarizing, setSummarizing] = useState(false);
  const [summary, setSummary] = useState<string | null>(null);
  const { t, i18n } = useTranslation();

  const { data: notes = [], isLoading: loading, error: loadError, refetch } = useQuery<ClientNote[]>({
    queryKey: ['client-notes', clientId],
    queryFn: () => crmApi.getNotesForClient(clientId),
  });

  const updateNotes = (update: (current: ClientNote[]) => ClientNote[]) => {
    queryClient.setQueryData<ClientNote[]>(['client-notes', clientId], (current) => update(current ?? []));
    // Notes also appear in the client's activity feed.
    queryClient.invalidateQueries({ queryKey: ['client-record', clientId] });
  };

  const editedNote = notes.find((note) => note.id === editingNoteId);
  const dirty = !!newNote.trim() || (!!editedNote && editingText !== editedNote.note);
  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);

  const handleAddNote = async () => {
    if (!newNote.trim()) {
      toast.error(t('editClient.toasts.noteEmpty'));
      return;
    }
    setSubmitting(true);
    try {
      const addedNote = await crmApi.createNoteForClient(clientId, { note: newNote });
      updateNotes((current) => [addedNote, ...current]);
      setNewNote("");
      toast.success(t('editClient.toasts.noteAdded'));
    } catch (error) {
      toast.error(getErrorMessage(error, t));
    } finally {
      setSubmitting(false);
    }
  };

  const handleEditNote = (note: ClientNote) => {
    setEditingNoteId(note.id);
    setEditingText(note.note);
  };

  const handleSaveEdit = async () => {
    if (!editingText.trim()) {
      toast.error(t('editClient.toasts.noteEmpty'));
      return;
    }
    if (editingNoteId === null) return;

    setUpdating(true);
    try {
      const updatedNote = await crmApi.updateNoteForClient(clientId, editingNoteId, { note: editingText });
      updateNotes((current) => current.map(note => note.id === editingNoteId ? updatedNote : note));
      setEditingNoteId(null);
      setEditingText("");
      toast.success(t('editClient.toasts.noteUpdated'));
    } catch (error) {
      toast.error(getErrorMessage(error, t));
    } finally {
      setUpdating(false);
    }
  };

  const handleCancelEdit = () => {
    setEditingNoteId(null);
    setEditingText("");
  };

  const handleDeleteNote = async () => {
    if (!noteToDelete) return;

    setDeleting(true);
    try {
      await crmApi.deleteNoteForClient(clientId, noteToDelete.id);
      updateNotes((current) => current.filter(note => note.id !== noteToDelete.id));
      toast.success(t('editClient.toasts.noteDeleted'));
    } catch (error) {
      toast.error(getErrorMessage(error, t));
    } finally {
      setDeleting(false);
      setNoteToDelete(null);
    }
  };

  // Helper to map language code to full name for the AI prompt
  const getLanguageName = (code: string) => {
    const languages: Record<string, string> = {
      'en': 'English',
      'es': 'Spanish',
      'fr': 'French',
      'de': 'German'
    };
    return languages[code] || 'English';
  };

  const handleSummarize = async () => {
    if (notes.length === 0) return;

    setSummarizing(true);
    try {
      const language = getLanguageName(i18n.language?.split('-')[0] || 'en');
      const response = await crmApi.summarizeClientNotes(clientId, language);
      if (response.success && response.data) {
        setSummary(response.data.summary);
      } else {
        toast.error(response.error || t('editClient.toasts.summarizeFailed'));
      }
    } catch (error) {
      toast.error(getErrorMessage(error, t));
    } finally {
      setSummarizing(false);
    }
  };

  return (
    <>
      <ProfessionalCard className="w-full max-w-4xl mx-auto mt-8 p-0 sm:p-6 backdrop-blur-sm bg-card/95 shadow-xl border-primary/10">
        <ProfessionalCardHeader className="pb-6 border-b border-border/50 flex flex-row flex-wrap items-center justify-between gap-3 space-y-0">
          <ProfessionalCardTitle as="h2" className="text-xl font-bold">{t('clients.client_notes')}</ProfessionalCardTitle>
          <ProfessionalButton
            onClick={handleSummarize}
            disabled={summarizing || notes.length === 0}
            variant="outline"
            size="sm"
            className={notes.length === 0 ? "opacity-50 cursor-not-allowed" : ""}
            leftIcon={summarizing ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
          >
            {t('clients.summarize_with_ai')}
          </ProfessionalButton>
        </ProfessionalCardHeader>
        <ProfessionalCardContent className="pt-6">
          <div className="space-y-6">
            <div className="space-y-4">
              <ProfessionalTextarea
                aria-label={t('clients.note_text')}
                placeholder={t('clients.add_new_note')}
                value={newNote}
                onChange={(e) => setNewNote(e.target.value)}
                rows={3}
                variant="filled"
              />
              <div className="flex justify-end">
                <ProfessionalButton
                  onClick={handleAddNote}
                  disabled={submitting}
                  variant="default"
                  size="sm"
                  leftIcon={submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}
                >
                  {t('clients.add_note')}
                </ProfessionalButton>
              </div>
            </div>

            <div className="border-t border-border/50 pt-6">
              {loading ? (
                <div className="flex items-center justify-center h-24">
                  <Loader2 className="h-6 w-6 animate-spin" />
                </div>
              ) : loadError && notes.length === 0 ? (
                <div role="alert" className="flex flex-col items-center gap-3 py-8 text-center text-muted-foreground">
                  <p>{getErrorMessage(loadError, t)}</p>
                  <ProfessionalButton size="sm" variant="outline" onClick={() => refetch()}>
                    {t('common.retry')}
                  </ProfessionalButton>
                </div>
              ) : (
                <div className="space-y-4">
                  {notes.length > 0 ? (
                    notes.map((note) => (
                      <div key={note.id} className="p-4 bg-muted/40 rounded-xl border border-border/50 hover:bg-muted/60 transition-colors">
                        {editingNoteId === note.id ? (
                          <div className="space-y-3">
                            <ProfessionalTextarea
                              aria-label={t('clients.note_text')}
                              value={editingText}
                              onChange={(e) => setEditingText(e.target.value)}
                              rows={3}
                              className="bg-background"
                            />
                            <div className="flex gap-2 justify-end">
                              <ProfessionalButton
                                size="sm"
                                variant="outline"
                                onClick={handleCancelEdit}
                                disabled={updating}
                                leftIcon={<X className="h-4 w-4" />}
                              >
                                {t('common.cancel')}
                              </ProfessionalButton>
                              <ProfessionalButton
                                size="sm"
                                onClick={handleSaveEdit}
                                disabled={updating}
                                leftIcon={updating ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                              >
                                {t('common.save')}
                              </ProfessionalButton>
                            </div>
                          </div>
                        ) : (
                          <div>
                            <div className="flex justify-between items-start gap-4">
                              <p className="text-sm flex-1 whitespace-pre-wrap">{note.note}</p>
                              {canManage(note) && (
                              <div className="flex gap-1 shrink-0">
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  onClick={() => handleEditNote(note)}
                                  className="h-8 w-8 p-0"
                                  aria-label={t('common.edit')}
                                >
                                  <Edit className="h-4 w-4" />
                                </Button>
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  onClick={() => setNoteToDelete(note)}
                                  className="h-8 w-8 p-0 text-destructive hover:text-destructive hover:bg-destructive/10"
                                  aria-label={t('common.delete')}
                                >
                                  <Trash2 className="h-4 w-4" />
                                </Button>
                              </div>
                              )}
                            </div>
                            <p className="text-xs text-muted-foreground mt-2 flex items-center gap-2">
                              <span>{new Date(note.created_at).toLocaleString()}</span>
                              {note.updated_at !== note.created_at && (
                                <span className="text-xs italic opacity-70">{t('editClient.notes.edited')}</span>
                              )}
                            </p>
                          </div>
                        )}
                      </div>
                    ))
                  ) : (
                    <div className="text-center py-8 text-muted-foreground">
                      <p>{t('clients.no_notes_for_this_client_yet')}</p>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>

      <Dialog open={!!noteToDelete} onOpenChange={() => setNoteToDelete(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('clients.delete_note')}</DialogTitle>
          </DialogHeader>
          <div className="py-4">
            <p>{t('clients.delete_note_confirmation')}</p>
            <div className="mt-4 p-3 bg-muted/50 rounded-lg text-sm border border-border/50">
              "{noteToDelete?.note}"
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setNoteToDelete(null)}>
              {t('common.cancel')}
            </Button>
            <Button
              variant="destructive"
              onClick={handleDeleteNote}
              disabled={deleting}
            >
              {deleting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {t('common.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    <Dialog open={!!summary} onOpenChange={(open) => !open && setSummary(null)}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
                <Sparkles className="h-5 w-5 text-primary" />
                {t('clients.client_notes_summary')}
            </DialogTitle>
          </DialogHeader>
          <div className="py-4 whitespace-pre-wrap leading-relaxed text-sm">
            {summary}
          </div>
          <DialogFooter>
            <Button onClick={() => setSummary(null)}>
              {t('common.close')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}