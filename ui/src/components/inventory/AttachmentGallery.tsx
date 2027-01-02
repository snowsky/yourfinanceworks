import React, { useState } from 'react';
import {
  Image as ImageIcon,
  FileText,
  Download,
  Trash2,
  Star,
  MoreVertical,
  Eye,
  Edit,
  Grid,
  List,
  Loader2
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger
} from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { cn, formatDate, formatDateTime } from '@/lib/utils';
import { toast } from 'sonner';
import { useTranslation } from 'react-i18next';
import { useConfirm } from '@/components/ui/confirm-dialog';
import { apiRequest, inventoryApi, saveBlob } from '@/lib/api';

export interface Attachment {
  id: number;
  item_id: number;
  filename: string;
  stored_filename: string;
  file_path: string;
  file_size: number;
  content_type: string;
  file_hash: string;
  attachment_type: 'image' | 'document';
  document_type?: string;
  description?: string;
  alt_text?: string;
  is_primary: boolean;
  display_order: number;
  image_width?: number;
  image_height?: number;
  has_thumbnail: boolean;
  thumbnail_path?: string;
  uploaded_by: number;
  uploader_name?: string;
  created_at: string;
  updated_at: string;
}

interface AttachmentGalleryProps {
  itemId: number;
  attachments: Attachment[];
  onAttachmentUpdate?: () => void;
  viewMode?: 'grid' | 'list';
  className?: string;
}

export const AttachmentGallery: React.FC<AttachmentGalleryProps> = ({
  itemId,
  attachments,
  onAttachmentUpdate,
  viewMode: initialViewMode = 'grid',
  className
}) => {
  const { t } = useTranslation();
  const { confirm, confirmDialog } = useConfirm();
  const [viewMode, setViewMode] = useState<'grid' | 'list'>(initialViewMode);
  const [selectedAttachment, setSelectedAttachment] = useState<Attachment | null>(null);
  const [editingAttachment, setEditingAttachment] = useState<Attachment | null>(null);
  const [loading, setLoading] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [imageUrls, setImageUrls] = useState<Record<number, string>>({});
  const [previewContent, setPreviewContent] = useState<string | null>(null);
  const [previewContentType, setPreviewContentType] = useState<string | null>(null);
  const [isContentTruncated, setIsContentTruncated] = useState(false);

  const imageAttachments = attachments.filter(att => att.attachment_type === 'image');
  const documentAttachments = attachments.filter(att => att.attachment_type === 'document');

  // Fetch blob URLs for image attachments
  React.useEffect(() => {
    const loadImageUrls = async () => {
      const newImageUrls: Record<number, string> = {};

      for (const attachment of imageAttachments) {
        const blobUrl = await fetchImageWithAuth(attachment.id);
        if (blobUrl) {
          newImageUrls[attachment.id] = blobUrl;
        }
      }

      setImageUrls(newImageUrls);
    };

    if (imageAttachments.length > 0) {
      loadImageUrls();
    }
  }, [attachments]);

  // Cleanup blob URLs on unmount
  React.useEffect(() => {
    return () => {
      Object.values(imageUrls).forEach(url => {
        URL.revokeObjectURL(url);
      });
    };
  }, [imageUrls]);

  const getFileIcon = (attachment: Attachment) => {
    if (attachment.attachment_type === 'image') {
      return <ImageIcon className="w-6 h-6 text-primary" />;
    } else if (attachment.content_type === 'application/pdf') {
      return <FileText className="w-6 h-6 text-destructive" />;
    } else {
      return <FileText className="w-6 h-6 text-muted-foreground" />;
    }
  };

  const formatFileSize = (bytes: number): string => {
    if (bytes === 0) return '0 Bytes';
    const k = 1024;
    const sizes = ['Bytes', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
  };

  const fetchImageWithAuth = async (attachmentId: number): Promise<string | null> => {
    try {
      const { blob } = await inventoryApi.fetchAttachmentFile(itemId, attachmentId);
      return URL.createObjectURL(blob);
    } catch (error) {
      console.error('Failed to fetch image with auth:', error);
      return null;
    }
  };

  const fetchAttachmentContent = async (attachmentId: number): Promise<{ content: string; contentType: string; isTruncated?: boolean } | null> => {
    try {
      const { blob, contentType } = await inventoryApi.fetchAttachmentFile(itemId, attachmentId);

      // For text files, read as text (shown as plain text, never as markup)
      if (contentType.startsWith('text/') || contentType === 'application/json' || contentType === 'application/javascript') {
        const text = await blob.text();
        const lines = text.split('\n');
        const isTruncated = lines.length > 100;
        const truncatedContent = isTruncated ? lines.slice(0, 100).join('\n') + `\n\n[${t('inventory.files.truncated')}]` : text;

        return {
          content: truncatedContent,
          contentType,
          isTruncated
        };
      }

      return null; // Not a text file
    } catch (error) {
      console.error('Failed to fetch attachment content:', error);
      return null;
    }
  };

  const handleDownload = async (attachment: Attachment) => {
    try {
      const { blob } = await inventoryApi.fetchAttachmentFile(itemId, attachment.id);
      saveBlob(blob, attachment.filename);
      toast.success(t('inventory.files.downloaded'));
    } catch (error) {
      toast.error(t('inventory.files.download_failed'));
    }
  };

  const handleDelete = async (attachment: Attachment) => {
    if (!(await confirm({ title: t('inventory.delete_attachment_title'), description: t('inventory.confirm_delete_attachment', { filename: attachment.filename }), confirmText: t('common.delete'), destructive: true }))) {
      return;
    }

    try {
      setLoading(true);
      await apiRequest(`/inventory/${itemId}/attachments/${attachment.id}`, {
        method: 'DELETE'
      });

      toast.success(t('inventory.files.deleted'));
      onAttachmentUpdate?.();
    } catch (error) {
      toast.error(t('inventory.files.delete_failed'));
    } finally {
      setLoading(false);
    }
  };

  const handleSetPrimary = async (attachment: Attachment) => {
    try {
      setLoading(true);
      await apiRequest(`/inventory/${itemId}/attachments/${attachment.id}/set-primary`, {
        method: 'POST'
      });

      toast.success(t('inventory.files.primary_updated'));
      onAttachmentUpdate?.();
    } catch (error) {
      toast.error(t('inventory.files.primary_failed'));
    } finally {
      setLoading(false);
    }
  };

  const handleUpdateMetadata = async (attachmentId: number, metadata: Partial<Attachment>) => {
    try {
      setLoading(true);
      await apiRequest(`/inventory/${itemId}/attachments/${attachmentId}`, {
        method: 'PUT',
        body: JSON.stringify(metadata)
      });

      toast.success(t('inventory.files.updated'));
      setEditingAttachment(null);
      onAttachmentUpdate?.();
    } catch (error) {
      toast.error(t('inventory.files.update_failed'));
    } finally {
      setLoading(false);
    }
  };

  const AttachmentCard: React.FC<{ attachment: Attachment }> = ({ attachment }) => {
    const [imageError, setImageError] = useState(false);

    const getThumbnailUrl = (attachment: Attachment) => {
      if (attachment.attachment_type === 'image') {
        // Blob URL once loaded (fetched with the organization header)
        return imageUrls[attachment.id] || null;
      }
      return null;
    };

    return (
      <Card className="group hover:shadow-md transition-shadow">
        <CardContent className="p-3 sm:p-4">
          {/* Image Preview or Icon */}
          <div className="aspect-square bg-muted rounded-lg mb-3 flex items-center justify-center overflow-hidden">
            {attachment.attachment_type === 'image' && !imageError ? (
              <img
                loading="lazy"
                decoding="async"
                src={getThumbnailUrl(attachment) ?? undefined}
                alt={attachment.alt_text || attachment.filename}
                className="w-full h-full object-cover"
                onError={() => setImageError(true)}
              />
            ) : (
              <div className="text-center">
                {getFileIcon(attachment)}
                <p className="text-xs text-muted-foreground mt-1">
                  {attachment.content_type.split('/')[1]?.toUpperCase() || 'FILE'}
                </p>
              </div>
            )}
          </div>

          {/* File Info */}
          <div className="space-y-2">
            <div className="flex items-start justify-between">
              <div className="flex-1 min-w-0">
                <h3 className="text-sm font-medium text-foreground truncate" title={attachment.filename}>
                  {attachment.filename}
                </h3>
                <p className="text-xs text-muted-foreground">
                  {formatFileSize(attachment.file_size)}
                </p>
              </div>

              {/* Primary Badge */}
              {attachment.is_primary && (
                <Badge variant="secondary" className="ml-2">
                  <Star className="w-3 h-3 mr-1" />
                  {t('inventory.files.primary')}
                </Badge>
              )}
            </div>

            {/* Description */}
            {attachment.description && (
              <p className="text-xs text-muted-foreground line-clamp-2" title={attachment.description}>
                {attachment.description}
              </p>
            )}

            {/* Document Type */}
            {attachment.document_type && (
              <Badge variant="outline" className="text-xs">
                {attachment.document_type}
              </Badge>
            )}

            {/* Actions */}
            <div className="flex items-center justify-between pt-2">
              <div className="flex space-x-1">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={async () => {
                    setSelectedAttachment(attachment);
                    setPreviewContent(null);
                    setPreviewContentType(null);
                    setIsContentTruncated(false);

                    // For text files, fetch content for preview
                    if (attachment.content_type?.startsWith('text/') ||
                      attachment.content_type === 'application/json' ||
                      attachment.content_type === 'application/javascript') {
                      const contentResult = await fetchAttachmentContent(attachment.id);
                      if (contentResult) {
                        setPreviewContent(contentResult.content);
                        setPreviewContentType(contentResult.contentType);
                        setIsContentTruncated(contentResult.isTruncated || false);
                      }
                    }

                    setPreviewOpen(true);
                  }}
                  className="h-10 w-10 p-0"
                  aria-label={t('inventory.files.preview_named', { name: attachment.filename })}
                >
                  <Eye className="w-4 h-4" />
                </Button>

                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => handleDownload(attachment)}
                  className="h-10 w-10 p-0"
                  aria-label={t('inventory.files.download_named', { name: attachment.filename })}
                >
                  <Download className="w-4 h-4" />
                </Button>
              </div>

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="sm" className="h-10 w-10 p-0" aria-label={t('inventory.files.more_named', { name: attachment.filename })}>
                    <MoreVertical className="w-4 h-4" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onClick={() => setEditingAttachment(attachment)}>
                    <Edit className="w-4 h-4 mr-2" />
                    {t('common.edit')}
                  </DropdownMenuItem>

                  {attachment.attachment_type === 'image' && !attachment.is_primary && (
                    <>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem onClick={() => handleSetPrimary(attachment)}>
                        <Star className="w-4 h-4 mr-2" />
                        {t('inventory.files.set_primary')}
                      </DropdownMenuItem>
                    </>
                  )}

                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onClick={() => handleDelete(attachment)}
                    className="text-destructive"
                  >
                    <Trash2 className="w-4 h-4 mr-2" />
                    {t('common.delete')}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
        </CardContent>
      </Card>
    );
  };

  const AttachmentListItem: React.FC<{ attachment: Attachment }> = ({ attachment }) => {
    return (
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 p-4 border rounded-lg hover:bg-muted">
        {/* Icon */}
        <div className="flex-shrink-0">
          {getFileIcon(attachment)}
        </div>

        {/* File Info */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center space-x-2">
            <h3 className="text-sm font-medium text-foreground truncate">
              {attachment.filename}
            </h3>
            {attachment.is_primary && (
              <Badge variant="secondary">
                <Star className="w-3 h-3 mr-1" />
                {t('inventory.files.primary')}
              </Badge>
            )}
          </div>

          <div className="flex items-center space-x-4 text-xs text-muted-foreground mt-1">
            <span>{formatFileSize(attachment.file_size)}</span>
            <span>{t(`inventory.files.type_${attachment.attachment_type}`)}</span>
            {attachment.document_type && <span>{attachment.document_type}</span>}
            <span>{formatDate(attachment.created_at)}</span>
          </div>

          {attachment.description && (
            <p className="text-sm text-muted-foreground mt-1 truncate">
              {attachment.description}
            </p>
          )}
        </div>

        {/* Actions */}
        <div className="flex items-center space-x-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={async () => {
              setSelectedAttachment(attachment);
              setPreviewContent(null);
              setPreviewContentType(null);
              setIsContentTruncated(false);

              // For text files, fetch content for preview
              if (attachment.content_type?.startsWith('text/') ||
                attachment.content_type === 'application/json' ||
                attachment.content_type === 'application/javascript') {
                const contentResult = await fetchAttachmentContent(attachment.id);
                if (contentResult) {
                  setPreviewContent(contentResult.content);
                  setPreviewContentType(contentResult.contentType);
                  setIsContentTruncated(contentResult.isTruncated || false);
                }
              }

              setPreviewOpen(true);
            }}
          >
            <Eye className="w-4 h-4 mr-2" />
            {t('common.preview')}
          </Button>

          <Button
            variant="ghost"
            size="sm"
            onClick={() => handleDownload(attachment)}
          >
            <Download className="w-4 h-4 mr-2" />
            {t('common.download')}
          </Button>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="sm" aria-label={t('inventory.files.more_named', { name: attachment.filename })}>
                <MoreVertical className="w-4 h-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => setEditingAttachment(attachment)}>
                <Edit className="w-4 h-4 mr-2" />
                {t('common.edit')}
              </DropdownMenuItem>

              {attachment.attachment_type === 'image' && !attachment.is_primary && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem onClick={() => handleSetPrimary(attachment)}>
                    <Star className="w-4 h-4 mr-2" />
                    {t('inventory.files.set_primary')}
                  </DropdownMenuItem>
                </>
              )}

              <DropdownMenuSeparator />
              <DropdownMenuItem
                onClick={() => handleDelete(attachment)}
                className="text-destructive"
              >
                <Trash2 className="w-4 h-4 mr-2" />
                {t('common.delete')}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    );
  };

  if (attachments.length === 0) {
    return (
      <Card className={className}>
        <CardContent className="p-8 text-center">
          <ImageIcon className="mx-auto w-12 h-12 text-muted-foreground mb-4" />
          <h3 className="text-lg font-medium text-foreground mb-2">{t('inventory.no_attachments')}</h3>
          <p className="text-muted-foreground">
            {t('inventory.attachments_description')}
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className={cn("space-y-6", className)}>
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-medium text-foreground">{t('inventory.attachments')}</h2>
          <p className="text-sm text-muted-foreground">
            {t('inventory.files.image_count', { count: imageAttachments.length })}, {t('inventory.files.document_count', { count: documentAttachments.length })}
          </p>
        </div>

        <div className="flex items-center space-x-2">
          <Button
            variant={viewMode === 'grid' ? 'default' : 'outline'}
            size="sm"
            onClick={() => setViewMode('grid')}
            aria-label={t('inventory.files.grid_view')}
            aria-pressed={viewMode === 'grid'}
          >
            <Grid className="w-4 h-4" />
          </Button>
          <Button
            variant={viewMode === 'list' ? 'default' : 'outline'}
            size="sm"
            onClick={() => setViewMode('list')}
            aria-label={t('inventory.files.list_view')}
            aria-pressed={viewMode === 'list'}
          >
            <List className="w-4 h-4" />
          </Button>
        </div>
      </div>

      {/* Loading Overlay */}
      {loading && (
        <div className="absolute inset-0 bg-background/75 flex items-center justify-center z-10">
          <Loader2 className="w-8 h-8 animate-spin text-primary" />
        </div>
      )}

      {/* Attachments Grid/List */}
      {viewMode === 'grid' ? (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
          {attachments.map((attachment) => (
            <AttachmentCard key={attachment.id} attachment={attachment} />
          ))}
        </div>
      ) : (
        <div className="space-y-2">
          {attachments.map((attachment) => (
            <AttachmentListItem key={attachment.id} attachment={attachment} />
          ))}
        </div>
      )}

      {/* Preview Dialog */}
      <Dialog open={previewOpen} onOpenChange={(open) => {
        setPreviewOpen(open);
        if (!open) {
          setPreviewContent(null);
          setPreviewContentType(null);
          setIsContentTruncated(false);
        }
      }}>
        <DialogContent className="max-w-4xl">
          <DialogHeader>
            <DialogTitle>{selectedAttachment?.filename}</DialogTitle>
          </DialogHeader>

          {selectedAttachment && (
            <div className="space-y-4">
              {/* Image Preview */}
              {selectedAttachment.attachment_type === 'image' ? (
                <div className="flex justify-center">
                  <img
                    loading="lazy"
                    decoding="async"
                    src={imageUrls[selectedAttachment.id] || '/placeholder-image.png'}
                    alt={selectedAttachment.alt_text || selectedAttachment.filename}
                    className="max-w-full max-h-96 object-contain rounded-lg"
                  />
                </div>
              ) : previewContent ? (
                <div className="bg-muted rounded-lg p-4">
                  <pre className="text-sm whitespace-pre-wrap overflow-auto max-h-96 font-mono">
                    {previewContent}
                  </pre>
                </div>
              ) : (
                <div className="flex items-center justify-center p-8 bg-muted rounded-lg">
                  {getFileIcon(selectedAttachment)}
                  <div className="ml-4">
                    <p className="font-medium">{selectedAttachment.filename}</p>
                    <p className="text-sm text-muted-foreground">
                      {formatFileSize(selectedAttachment.file_size)} • {selectedAttachment.content_type}
                    </p>
                  </div>
                </div>
              )}

              {/* Metadata */}
              <div className="grid grid-cols-2 gap-4 text-sm">
                <div>
                  <Label className="font-medium">{t('inventory.files.type')}</Label>
                  <p>{t(`inventory.files.type_${selectedAttachment.attachment_type}`)}</p>
                  {previewContent && previewContentType && (
                    <p className="text-xs text-muted-foreground mt-1">{previewContentType}</p>
                  )}
                </div>

                <div>
                  <Label className="font-medium">{t('inventory.files.size')}</Label>
                  <p>{formatFileSize(selectedAttachment.file_size)}</p>
                  {isContentTruncated && (
                    <p className="text-xs text-warning mt-1">{t('inventory.files.truncated')}</p>
                  )}
                </div>

                {selectedAttachment.document_type && (
                  <div>
                    <Label className="font-medium">{t('inventory.files.document_type')}</Label>
                    <p>{selectedAttachment.document_type}</p>
                  </div>
                )}

                <div>
                  <Label className="font-medium">{t('inventory.files.uploaded_on')}</Label>
                  <p>{formatDateTime(selectedAttachment.created_at)}</p>
                </div>

                {selectedAttachment.description && (
                  <div className="col-span-2">
                    <Label className="font-medium">{t('inventory.description')}</Label>
                    <p>{selectedAttachment.description}</p>
                  </div>
                )}
              </div>

              {/* Actions */}
              <div className="flex justify-end space-x-2">
                <Button
                  variant="outline"
                  onClick={() => handleDownload(selectedAttachment)}
                >
                  <Download className="w-4 h-4 mr-2" />
                  {t('common.download')}
                </Button>

                {selectedAttachment.attachment_type === 'image' && !selectedAttachment.is_primary && (
                  <Button
                    variant="outline"
                    onClick={() => handleSetPrimary(selectedAttachment)}
                  >
                    <Star className="w-4 h-4 mr-2" />
                    {t('inventory.files.set_primary')}
                  </Button>
                )}

                <Button
                  variant="outline"
                  onClick={() => setEditingAttachment(selectedAttachment)}
                >
                  <Edit className="w-4 h-4 mr-2" />
                  {t('common.edit')}
                </Button>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>

      {/* Edit Dialog */}
      <Dialog open={!!editingAttachment} onOpenChange={() => setEditingAttachment(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('inventory.files.edit')}</DialogTitle>
          </DialogHeader>

          {editingAttachment && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const formData = new FormData(e.target as HTMLFormElement);
                const metadata = {
                  description: formData.get('description') as string,
                  alt_text: formData.get('alt_text') as string,
                  display_order: parseInt(formData.get('display_order') as string) || 0
                };
                handleUpdateMetadata(editingAttachment.id, metadata);
              }}
              className="space-y-4"
            >
              <div>
                <Label htmlFor="description">{t('inventory.description')}</Label>
                <Textarea
                  id="description"
                  name="description"
                  defaultValue={editingAttachment.description || ''}
                  placeholder={t('inventory.files.description_placeholder')}
                />
              </div>

              {editingAttachment.attachment_type === 'image' && (
                <div>
                  <Label htmlFor="alt_text">{t('inventory.files.alt_text')}</Label>
                  <Input
                    id="alt_text"
                    name="alt_text"
                    defaultValue={editingAttachment.alt_text || ''}
                    placeholder={t('inventory.files.alt_text_placeholder')}
                  />
                </div>
              )}

              <div>
                <Label htmlFor="display_order">{t('inventory.files.display_order')}</Label>
                <Input
                  id="display_order"
                  name="display_order"
                  type="number"
                  defaultValue={editingAttachment.display_order}
                  min="0"
                />
              </div>

              <div className="flex justify-end space-x-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setEditingAttachment(null)}
                >
                  {t('common.cancel')}
                </Button>
                <Button type="submit" disabled={loading}>
                  {loading ? (
                    <>
                      <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                      {t('common.saving')}
                    </>
                  ) : (
                    t('common.save')
                  )}
                </Button>
              </div>
            </form>
          )}
        </DialogContent>
      </Dialog>
      {confirmDialog}
    </div>
  );
};

export default AttachmentGallery;
