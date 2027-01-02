import React, { useState, useCallback } from 'react';
import { useDropzone } from 'react-dropzone';
import { useTranslation } from 'react-i18next';
import {
  Upload,
  X,
  File,
  Image as ImageIcon,
  AlertCircle,
  CheckCircle,
  Loader2,
  FileText
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { cn } from '@/lib/utils';
import { apiRequest, getErrorMessage } from '@/lib/api';

export interface FileUploadItem {
  id: string;
  file: File;
  status: 'pending' | 'uploading' | 'completed' | 'error';
  error?: string;
  preview?: string;
}

interface AttachmentUploadProps {
  itemId: number;
  onUploadComplete?: (attachments: any[]) => void;
  onUploadError?: (error: string) => void;
  maxFiles?: number;
  maxFileSize?: number; // in MB
  allowedTypes?: string[];
  className?: string;
}

const ALLOWED_IMAGE_TYPES = [
  'image/jpeg', 'image/jpg', 'image/png', 'image/gif',
  'image/webp', 'image/bmp', 'image/tiff'
];

const ALLOWED_DOCUMENT_TYPES = [
  'application/pdf', 'application/msword',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'text/plain', 'text/csv'
];

// File picker / drop filter: every allowed type with its extensions (documents included).
const DROPZONE_ACCEPT: Record<string, string[]> = {
  'image/jpeg': ['.jpg', '.jpeg'],
  'image/png': ['.png'],
  'image/gif': ['.gif'],
  'image/webp': ['.webp'],
  'image/bmp': ['.bmp'],
  'image/tiff': ['.tif', '.tiff'],
  'application/pdf': ['.pdf'],
  'application/msword': ['.doc'],
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
  'application/vnd.ms-excel': ['.xls'],
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
  'text/plain': ['.txt'],
  'text/csv': ['.csv'],
};

export const AttachmentUpload: React.FC<AttachmentUploadProps> = ({
  itemId,
  onUploadComplete,
  onUploadError,
  maxFiles = 10,
  maxFileSize = 10, // 10MB default
  allowedTypes = [...ALLOWED_IMAGE_TYPES, ...ALLOWED_DOCUMENT_TYPES],
  className
}) => {
  const { t } = useTranslation();
  const [uploadItems, setUploadItems] = useState<FileUploadItem[]>([]);
  const [isUploading, setIsUploading] = useState(false);

  const validateFile = (file: File): string | null => {
    // Check file size
    if (file.size > maxFileSize * 1024 * 1024) {
      return t('inventory.files.too_large', { name: file.name, size: maxFileSize });
    }

    // Check file type
    if (!allowedTypes.includes(file.type)) {
      return t('inventory.files.wrong_type', { name: file.name });
    }

    return null;
  };

  const createPreview = (file: File): Promise<string | undefined> => {
    return new Promise((resolve) => {
      if (file.type.startsWith('image/')) {
        const reader = new FileReader();
        reader.onload = (e) => {
          resolve(e.target?.result as string);
        };
        reader.readAsDataURL(file);
      } else {
        resolve(undefined);
      }
    });
  };

  const onDrop = useCallback(async (acceptedFiles: File[]) => {
    const validFiles = acceptedFiles.filter(file => {
      const error = validateFile(file);
      if (error) {
        onUploadError?.(error);
        return false;
      }
      return true;
    });

    if (validFiles.length === 0) return;

    // Check total file limit
    const currentCount = uploadItems.length;
    const availableSlots = maxFiles - currentCount;
    const filesToAdd = validFiles.slice(0, availableSlots);

    if (filesToAdd.length < validFiles.length) {
      onUploadError?.(t('inventory.files.too_many', { max: maxFiles }));
    }

    // Create upload items with previews
    const newItems: FileUploadItem[] = await Promise.all(
      filesToAdd.map(async (file) => {
        const preview = await createPreview(file);
        return {
          id: `${Date.now()}-${Math.random().toString(36).substr(2, 9)}`,
          file,
          status: 'pending' as const,
          preview
        };
      })
    );

    setUploadItems(prev => [...prev, ...newItems]);
  }, [uploadItems.length, maxFiles, maxFileSize, allowedTypes, onUploadError, t]);

  const { getRootProps, getInputProps, isDragActive, open } = useDropzone({
    onDrop,
    // Say why a file was refused instead of silently ignoring it.
    onDropRejected: (rejections) => {
      rejections.forEach(({ file, errors }) => {
        onUploadError?.(errors[0]?.code === 'file-too-large'
          ? t('inventory.files.too_large', { name: file.name, size: maxFileSize })
          : t('inventory.files.wrong_type', { name: file.name }));
      });
    },
    accept: DROPZONE_ACCEPT,
    maxSize: maxFileSize * 1024 * 1024,
    multiple: true,
    noKeyboard: true, // the browse button below is the keyboard way in
    disabled: uploadItems.length >= maxFiles || isUploading
  });

  const removeFile = (id: string) => {
    setUploadItems(prev => prev.filter(item => item.id !== id));
  };

  const uploadFile = (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return apiRequest(`/inventory/${itemId}/attachments`, { method: 'POST', body: formData });
  };

  const setItem = (id: string, changes: Partial<FileUploadItem>) =>
    setUploadItems(prev => prev.map(item => (item.id === id ? { ...item, ...changes } : item)));

  const uploadAllFiles = async () => {
    // Failed files stay listed, so this is also the retry
    const waiting = uploadItems.filter(item => item.status === 'pending' || item.status === 'error');
    if (waiting.length === 0) return;

    setIsUploading(true);
    const results: any[] = [];

    // Upload files sequentially to avoid overwhelming the server
    for (const item of waiting) {
      setItem(item.id, { status: 'uploading', error: undefined });
      try {
        results.push(await uploadFile(item.file));
        setItem(item.id, { status: 'completed' });
      } catch (error) {
        setItem(item.id, { status: 'error', error: getErrorMessage(error, t) });
      }
    }

    setIsUploading(false);

    if (results.length > 0) {
      onUploadComplete?.(results);
    }
    if (results.length < waiting.length) {
      onUploadError?.(t('inventory.files.upload_failed', { count: waiting.length - results.length }));
    }

    setTimeout(() => {
      setUploadItems(prev => prev.filter(item => item.status !== 'completed'));
    }, 3000);
  };

  const clearAllFiles = () => {
    setUploadItems([]);
  };

  const getFileIcon = (file: File) => {
    if (file.type.startsWith('image/')) {
      return <ImageIcon className="w-8 h-8 text-primary" />;
    } else if (file.type === 'application/pdf') {
      return <FileText className="w-8 h-8 text-destructive" />;
    } else {
      return <File className="w-8 h-8 text-muted-foreground" />;
    }
  };

  const getStatusIcon = (status: FileUploadItem['status']) => {
    switch (status) {
      case 'completed':
        return <CheckCircle className="w-4 h-4 text-success" />;
      case 'error':
        return <AlertCircle className="w-4 h-4 text-destructive" />;
      case 'uploading':
        return <Loader2 className="w-4 h-4 text-primary animate-spin" />;
      default:
        return null;
    }
  };

  return (
    <div className={cn("touch-targets space-y-4", className)}>
      {/* Upload Zone */}
      <Card>
        <CardContent className="p-4 sm:p-6">
          <div
            {...getRootProps()}
            className={cn(
              "border-2 border-dashed rounded-lg p-4 text-center sm:p-8 cursor-pointer transition-colors",
              isDragActive
                ? "border-primary bg-primary/10"
                : "border-border hover:border-primary/50",
              (uploadItems.length >= maxFiles || isUploading) && "opacity-50 cursor-not-allowed"
            )}
          >
            <input {...getInputProps()} aria-label={t('inventory.files.choose')} />
            <Upload className="mx-auto w-12 h-12 text-muted-foreground mb-4" />
            <p className="text-lg font-medium text-foreground mb-2">
              {isDragActive ? t('inventory.files.drop_here') : t('inventory.files.drag_here')}
            </p>
            <Button
              type="button"
              variant="outline"
              className="mb-4"
              onClick={(e) => { e.stopPropagation(); open(); }}
              disabled={uploadItems.length >= maxFiles || isUploading}
            >
              {t('inventory.files.browse')}
            </Button>
            <div className="text-xs text-muted-foreground space-y-1">
              <p>{t('inventory.files.limits', { max: maxFiles, size: maxFileSize })}</p>
              <p>{t('inventory.files.supported')}</p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* File List */}
      {uploadItems.length > 0 && (
        <Card>
          <CardContent className="p-4">
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-medium text-foreground">
                  {t('inventory.files.to_upload', { count: uploadItems.length })}
                </h3>
                <div className="flex space-x-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={clearAllFiles}
                    disabled={isUploading}
                  >
                    {t('inventory.files.clear_all')}
                  </Button>
                  <Button
                    size="sm"
                    onClick={uploadAllFiles}
                    disabled={isUploading}
                  >
                    {isUploading ? (
                      <>
                        <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                        {t('inventory.files.uploading')}
                      </>
                    ) : (
                      <>
                        <Upload className="w-4 h-4 mr-2" />
                        {t('inventory.files.upload_all')}
                      </>
                    )}
                  </Button>
                </div>
              </div>

              <div className="space-y-2 max-h-60 overflow-y-auto">
                {uploadItems.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-center space-x-3 p-3 bg-muted rounded-lg"
                  >
                    {/* File Preview/Icon */}
                    <div className="flex-shrink-0">
                      {item.preview ? (
                        <img
                          loading="lazy"
                          decoding="async"
                          src={item.preview}
                          alt={item.file.name}
                          className="w-10 h-10 object-cover rounded"
                        />
                      ) : (
                        getFileIcon(item.file)
                      )}
                    </div>

                    {/* File Info */}
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium text-foreground truncate">
                        {item.file.name}
                      </p>
                      <p className="text-xs text-muted-foreground">
                        {(item.file.size / 1024 / 1024).toFixed(2)} MB
                      </p>

                      {/* Error Message */}
                      {item.status === 'error' && item.error && (
                        <p role="alert" className="text-xs text-destructive mt-1">{item.error}</p>
                      )}
                    </div>

                    {/* Status Icon */}
                    <div className="flex-shrink-0">
                      {getStatusIcon(item.status)}
                    </div>

                    {/* Remove Button */}
                    {(item.status === 'pending' || item.status === 'error') && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => removeFile(item.id)}
                        disabled={isUploading}
                        aria-label={t('inventory.remove_named', { name: item.file.name })}
                        className="text-muted-foreground hover:text-foreground"
                      >
                        <X className="w-4 h-4" />
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Usage Info */}
      <div className="text-xs text-muted-foreground text-center">
        <p>{t('inventory.files.storage_note')}</p>
        <p>{t('inventory.files.optimized_note')}</p>
      </div>
    </div>
  );
};

export default AttachmentUpload;
