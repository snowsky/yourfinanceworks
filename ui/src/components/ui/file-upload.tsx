import type React from 'react';
import { useEffect, useState, useRef, useCallback } from 'react';
import { Button } from './button';
import { Upload, X, Eye, Trash2, CheckSquare, Square, FileText, Image as ImageIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from './dialog';

export interface FileData {
  file: File;
  name: string;
  size: number;
  type: string;
  originalSize?: number;
  compressed?: boolean;
  compressionRatio?: number;
  thumbnailUrl?: string;
  previewUrl?: string;
}

interface FileUploadProps {
  onFilesSelected: (files: FileData[]) => void;
  maxFiles?: number;
  allowedTypes?: string[];
  title?: string;
  maxFileSize?: number; // in MB
  selectedFiles?: FileData[];
  onRemoveFile?: (index: number) => void;
  uploading?: boolean;
  enableCompression?: boolean;
  enableBulkOperations?: boolean;
  customText?: {
    dragAndDrop?: string;
    supports?: string;
  };
}

// Photos are scaled by their short side: a long receipt keeps its full width, so
// small print stays readable.
const MAX_SHORT_SIDE = 1600;

/** `image/jpeg` → `JPEG`, for people. */
const typeName = (type: string) => type.split('/').pop()!.toUpperCase();

export function FileUpload({
  onFilesSelected,
  maxFiles = 5,
  allowedTypes = ['image/jpeg', 'image/png', 'image/jpg', 'application/pdf'],
  title,
  maxFileSize = 10,
  selectedFiles = [],
  onRemoveFile,
  uploading = false,
  enableCompression = true,
  enableBulkOperations = true,
  customText,
}: FileUploadProps) {
  const { t } = useTranslation();
  const [dragActive, setDragActive] = useState(false);
  const [bulkMode, setBulkMode] = useState(false);
  const [selectedIndices, setSelectedIndices] = useState<Set<number>>(new Set());
  const [previewFile, setPreviewFile] = useState<FileData | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const areaRef = useRef<HTMLDivElement>(null);
  const fileCount = selectedFiles.length;
  const previousCount = useRef(fileCount);
  const full = fileCount >= maxFiles;

  // Removing a file can remove the focused button with it; carry on at "browse".
  useEffect(() => {
    if (fileCount < previousCount.current && document.activeElement === document.body) {
      areaRef.current?.querySelector('button')?.focus();
    }
    previousCount.current = fileCount;
  }, [fileCount]);

  // File Preview Functions
  const handleFilePreview = (fileData: FileData) => {
    setPreviewFile(fileData);
  };

  // Compression Function
  const compressImage = useCallback(async (file: File): Promise<{ blob: Blob; compressed: boolean; compressionRatio?: number }> => {
    return new Promise((resolve) => {
      // Skip compression for small files
      if (file.size < 500 * 1024) { // Less than 500KB
        resolve({ blob: file, compressed: false });
        return;
      }

      const canvas = document.createElement('canvas');
      const ctx = canvas.getContext('2d');
      const img = new Image();

      img.onload = () => {
        URL.revokeObjectURL(img.src);
        const ratio = Math.min(1, MAX_SHORT_SIDE / Math.min(img.width, img.height));
        const newWidth = Math.floor(img.width * ratio);
        const newHeight = Math.floor(img.height * ratio);

        canvas.width = newWidth;
        canvas.height = newHeight;

        // Draw and compress
        if (ctx) {
          // JPEG has no transparency; without this, clear areas turn black.
          ctx.fillStyle = '#fff';
          ctx.fillRect(0, 0, newWidth, newHeight);
        }
        ctx?.drawImage(img, 0, 0, newWidth, newHeight);

        canvas.toBlob(
          (blob) => {
            if (blob && blob.size < file.size) {
              const compressionRatio = file.size / blob.size;
              resolve({
                blob,
                compressed: true,
                compressionRatio,
              });
            } else {
              resolve({ blob: file, compressed: false });
            }
          },
          'image/jpeg',
          0.8 // 80% quality
        );
      };

      img.onerror = () => {
        resolve({ blob: file, compressed: false });
      };

      img.src = URL.createObjectURL(file);
    });
  }, []);

  // Process Files
  const processFiles = useCallback(async (files: FileList | File[]): Promise<FileData[]> => {
    const fileArray = Array.from(files);
    const processedFiles: FileData[] = [];

    for (const file of fileArray) {
      // Validate file type
      if (!allowedTypes.includes(file.type)) {
        toast.error(t('fileUpload.typeNotAllowed', { name: file.name }));
        continue;
      }

      // Validate file size
      if (file.size > maxFileSize * 1024 * 1024) {
        toast.error(t('fileUpload.tooLarge', { name: file.name, size: maxFileSize }));
        continue;
      }

      let processedFile = file;
      const originalSize = file.size;
      let compressed = false;
      let compressionRatio;

      // Compress images if enabled
      if (enableCompression && file.type.startsWith('image/')) {
        try {
          const compressionResult = await compressImage(file);
          if (compressionResult.compressed) {
            processedFile = new File([compressionResult.blob], file.name, {
              type: compressionResult.blob.type,
              lastModified: Date.now(),
            });
            compressed = true;
            compressionRatio = compressionResult.compressionRatio;
          }
        } catch (error) {
          console.error('Compression failed:', error);
        }
      }

      // Create thumbnail for images
      let thumbnailUrl: string | undefined;
      let previewUrl: string | undefined;

      if (file.type.startsWith('image/')) {
        thumbnailUrl = URL.createObjectURL(processedFile);
        previewUrl = thumbnailUrl;
      }

      processedFiles.push({
        file: processedFile,
        name: file.name,
        size: processedFile.size,
        type: file.type,
        originalSize: compressed ? originalSize : undefined,
        compressed,
        compressionRatio,
        thumbnailUrl,
        previewUrl,
      });
    }

    return processedFiles;
  }, [allowedTypes, maxFileSize, enableCompression, compressImage, t]);

  // Handle File Selection
  const handleFileSelection = useCallback(async (files: FileList | File[]) => {
    const processedFiles = await processFiles(files);
    if (processedFiles.length > 0) {
      onFilesSelected(processedFiles);
    }
  }, [processFiles, onFilesSelected]);

  // Bulk Operations
  const toggleBulkMode = () => {
    setBulkMode(!bulkMode);
    setSelectedIndices(new Set());
  };

  const toggleFileSelection = (index: number) => {
    const newSelection = new Set(selectedIndices);
    if (newSelection.has(index)) {
      newSelection.delete(index);
    } else {
      newSelection.add(index);
    }
    setSelectedIndices(newSelection);
  };

  const bulkDelete = () => {
    if (selectedIndices.size === 0) return;

    const indicesToRemove = Array.from(selectedIndices).sort((a, b) => b - a);
    indicesToRemove.forEach(index => {
      if (onRemoveFile) onRemoveFile(index);
    });
    setSelectedIndices(new Set());
    setBulkMode(false);
    toast.success(t('fileUpload.removed', { count: indicesToRemove.length }));
  };

  // Drag and Drop
  const handleDrag = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === 'dragenter' || e.type === 'dragover') {
      setDragActive(true);
    } else if (e.type === 'dragleave') {
      setDragActive(false);
    }
  }, []);

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);

    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      handleFileSelection(e.dataTransfer.files);
    }
  }, [handleFileSelection]);

  // File Type Icon
  const getFileTypeIcon = (type: string) => {
    if (type.startsWith('image/')) {
      return <ImageIcon className="w-5 h-5 text-primary" />;
    }
    return <FileText className="w-5 h-5 text-muted-foreground" />;
  };

  // Format File Size
  const formatFileSize = (bytes: number): string => {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h3 className="text-lg font-medium">{title ?? t('fileUpload.title')}</h3>
        {enableBulkOperations && selectedFiles.length > 0 && (
          <Button
            type="button"
            variant={bulkMode ? "default" : "outline"}
            size="sm"
            onClick={toggleBulkMode}
          >
            {bulkMode ? <X className="w-4 h-4 mr-2" /> : <CheckSquare className="w-4 h-4 mr-2" />}
            {bulkMode ? t('common.cancel') : t('fileUpload.select')}
          </Button>
        )}
      </div>

      {/* Selected Files */}
      {selectedFiles.length > 0 && (
        <div className="space-y-2">
          {selectedFiles.map((fileData, index) => (
            <div
              key={index}
              className={`flex items-center justify-between p-3 border rounded-lg ${
                bulkMode && selectedIndices.has(index) ? 'bg-primary/10 border-primary/40' : 'bg-muted/50'
              }`}
            >
              {bulkMode && (
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={selectedIndices.has(index)}
                  aria-label={fileData.name}
                  onClick={() => toggleFileSelection(index)}
                  className="-my-2 -ml-2 mr-1 inline-flex size-10 items-center justify-center rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {selectedIndices.has(index) ? (
                    <CheckSquare className="w-5 h-5 text-primary" />
                  ) : (
                    <Square className="w-5 h-5 text-muted-foreground" />
                  )}
                </button>
              )}

              <div className="flex items-center flex-1 min-w-0">
                {getFileTypeIcon(fileData.type)}
                <div className="ml-3 flex-1 min-w-0">
                  <p className="text-sm font-medium truncate">{fileData.name}</p>
                  <p className="text-xs text-muted-foreground">
                    {formatFileSize(fileData.size)}
                    {fileData.originalSize && fileData.originalSize !== fileData.size && (
                      <span className="text-success font-medium ml-1">
                        • {t('fileUpload.compressed', { percent: Math.round((1 - fileData.size / fileData.originalSize) * 100) })}
                      </span>
                    )}
                  </p>
                </div>
              </div>

              {fileData.previewUrl && !bulkMode && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => handleFilePreview(fileData)}
                  aria-label={t('fileUpload.previewNamed', { name: fileData.name })}
                >
                  <Eye className="w-4 h-4" />
                </Button>
              )}

              {onRemoveFile && !bulkMode && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => onRemoveFile?.(index)}
                  aria-label={t('fileUpload.removeNamed', { name: fileData.name })}
                  disabled={uploading}
                >
                  <X className="w-4 h-4" />
                </Button>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Bulk Actions */}
      {bulkMode && selectedIndices.size > 0 && (
        <div className="flex gap-2">
          <Button
            type="button"
            variant="destructive"
            size="sm"
            onClick={bulkDelete}
          >
            <Trash2 className="w-4 h-4 mr-2" />
            {t('common.remove')} ({selectedIndices.size})
          </Button>
        </div>
      )}

      {/* Upload Area */}
      {full && <p className="text-sm text-muted-foreground">{t('fileUpload.full')}</p>}
      <div
        ref={areaRef}
        hidden={full}
        className={`border-2 border-dashed rounded-lg p-6 text-center transition-colors ${
          dragActive
            ? 'border-primary bg-primary/10'
            : 'border-border hover:border-muted-foreground/50'
        }`}
        onDragEnter={handleDrag}
        onDragLeave={handleDrag}
        onDragOver={handleDrag}
        onDrop={handleDrop}
      >
        <Upload className="w-8 h-8 mx-auto mb-2 text-muted-foreground" />
        <p className="text-sm text-muted-foreground mb-2">
          {customText?.dragAndDrop || t('fileUpload.dropHere')}{' '}
          <button
            type="button"
            className="min-h-6 rounded text-primary hover:underline underline-offset-2 font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            onClick={() => fileInputRef.current?.click()}
          >
            {t('fileUpload.browse')}
          </button>
        </p>
        <p className="text-xs text-muted-foreground">
          {customText?.supports || t('fileUpload.supports', { types: [...new Set(allowedTypes.map(typeName))].join(', '), size: maxFileSize })}
        </p>
        <input
          ref={fileInputRef}
          type="file"
          multiple={maxFiles > 1}
          accept={allowedTypes.join(',')}
          onChange={(e) => {
            if (e.target.files) {
              // Copy first: clearing the input, so the same file can be picked again, empties the list.
              handleFileSelection(Array.from(e.target.files));
              e.target.value = '';
            }
          }}
          className="hidden"
        />
      </div>

      <Dialog open={!!previewFile} onOpenChange={open => { if (!open) setPreviewFile(null); }}>
        <DialogContent className="max-h-[90dvh] max-w-3xl overflow-y-auto">
          {previewFile && (
            <>
              <DialogHeader>
                <DialogTitle className="break-all pr-8">{previewFile.name}</DialogTitle>
                <DialogDescription>{typeName(previewFile.type)} · {formatFileSize(previewFile.size)}</DialogDescription>
              </DialogHeader>
              <img src={previewFile.previewUrl} alt={previewFile.name} className="mx-auto max-w-full" />
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
