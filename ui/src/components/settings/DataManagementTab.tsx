import React, { useState } from "react";
import { useTranslation } from "react-i18next";
import { useConfirm } from "@/components/ui/confirm-dialog";
import {
    Database, Download, Upload, Loader2
} from "lucide-react";
import { toast } from "sonner";
import { settingsApi, getErrorMessage } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
    ProfessionalCard,
    ProfessionalCardHeader,
    ProfessionalCardTitle,
    ProfessionalCardContent,
} from "@/components/ui/professional-card";
import { useMutation } from "@tanstack/react-query";

interface DataManagementTabProps {
    isAdmin: boolean;
}

export const DataManagementTab: React.FC<DataManagementTabProps> = ({ isAdmin }) => {
    const { t } = useTranslation();
    const { confirm, confirmDialog } = useConfirm();
    const [selectedFile, setSelectedFile] = useState<File | null>(null);

    const exportMutation = useMutation({
        mutationFn: () => settingsApi.exportData(),
        onSuccess: () => {
            toast.success(t('settings.data_management.data_exported_successfully'));
        },
        onError: (error) => {
            toast.error(getErrorMessage(error, t));
        }
    });

    const importMutation = useMutation({
        mutationFn: (file: File) => settingsApi.importData(file),
        onSuccess: (result) => {
            toast.success(t('settings.data_management.data_imported_successfully', { imported_counts: JSON.stringify(result.imported_counts) }));
            setSelectedFile(null);
            const fileInput = document.getElementById('import-file') as HTMLInputElement;
            if (fileInput) fileInput.value = '';
        },
        onError: (error) => {
            toast.error(getErrorMessage(error, t));
        }
    });

    const handleExportData = () => {
        if (!isAdmin) return;
        exportMutation.mutate();
    };

    const handleFileSelect = (event: React.ChangeEvent<HTMLInputElement>) => {
        const file = event.target.files?.[0];
        if (file) {
            if (!file.name.endsWith('.sqlite')) {
                toast.error(t('settings.data_management.please_select_sqlite_file'));
                return;
            }
            setSelectedFile(file);
        }
    };

    const handleImportData = async () => {
        if (!isAdmin) return;
        if (!selectedFile) {
            toast.error(t('settings.data_management.please_select_file_to_import'));
            return;
        }
        const confirmed = await confirm({
            title: t('settings.data_management.import_confirm_title'),
            description: t('settings.data_management.import_confirm_body'),
            variant: 'destructive',
        });
        if (!confirmed) return;
        importMutation.mutate(selectedFile);
    };

    return (
        <div className="space-y-6">
            {/* Data Overview Section */}
            <ProfessionalCard>
                <ProfessionalCardHeader>
                    <ProfessionalCardTitle className="flex items-center gap-2">
                        <Database className="h-5 w-5" />
                        {t('settings.data_management.title')}
                    </ProfessionalCardTitle>
                    <p className="text-sm text-muted-foreground">
                        {t('settings.data_management.description')}
                    </p>
                </ProfessionalCardHeader>
                <ProfessionalCardContent>
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                        <div className="text-center p-4 bg-muted/50 rounded-lg border border-border">
                            <div className="text-2xl font-bold text-primary">📊</div>
                            <h3 className="font-medium text-foreground mt-2">{t('settings.data_management.complete_backup')}</h3>
                            <p className="text-sm text-muted-foreground mt-1">{t('settings.data_management.complete_backup_description')}</p>
                        </div>
                        <div className="text-center p-4 bg-muted/50 rounded-lg border border-border">
                            <div className="text-2xl font-bold text-primary">🔄</div>
                            <h3 className="font-medium text-foreground mt-2">{t('settings.data_management.easy_restore')}</h3>
                            <p className="text-sm text-muted-foreground mt-1">{t('settings.data_management.easy_restore_description')}</p>
                        </div>
                        <div className="text-center p-4 bg-muted/50 rounded-lg border border-border">
                            <div className="text-2xl font-bold text-primary">🔒</div>
                            <h3 className="font-medium text-foreground mt-2">{t('settings.data_management.data_control')}</h3>
                            <p className="text-sm text-muted-foreground mt-1">{t('settings.data_management.data_control_description')}</p>
                        </div>
                    </div>
                </ProfessionalCardContent>
            </ProfessionalCard>

            {/* Import Section */}
            <ProfessionalCard>
                <ProfessionalCardHeader>
                    <ProfessionalCardTitle className="flex items-center gap-2">
                        <Upload className="h-5 w-5" />
                        {t('settings.data_management.import_data')}
                    </ProfessionalCardTitle>
                    <p className="text-sm text-muted-foreground">
                        {t('settings.data_management.import_data_description')}
                    </p>
                </ProfessionalCardHeader>
                <ProfessionalCardContent className="space-y-6">
                    <div className="bg-warning/10 border border-warning/30 rounded-lg p-4">
                        <div className="flex items-start gap-3">
                            <div className="text-warning text-lg">⚠️</div>
                            <div>
                                <h4 className="font-medium text-warning mb-1">{t('settings.data_management.important_warning')}</h4>
                                <p className="text-sm text-warning">
                                    {t('settings.data_management.importing_data_warning_strong')}
                                    {t('settings.data_management.importing_data_warning_cannot_be_undone')}
                                </p>
                            </div>
                        </div>
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                        <div className="space-y-4">
                            <div>
                                <Label htmlFor="import-file" className="text-base font-medium">{t('settings.data_management.select_backup_file')}</Label>
                                <p className="text-sm text-muted-foreground mb-3">
                                    {t('settings.data_management.choose_sqlite_file')}
                                </p>
                                <Input
                                    id="import-file"
                                    type="file"
                                    accept=".sqlite"
                                    onChange={handleFileSelect}
                                    disabled={importMutation.isPending}
                                    className="cursor-pointer"
                                />
                                {selectedFile && (
                                    <div className="mt-3 p-3 bg-success/10 border border-success/30 rounded-lg">
                                        <div className="flex items-center gap-2 text-sm">
                                            <div className="w-2 h-2 bg-success rounded-full"></div>
                                            <span className="font-medium">{t('settings.data_management.file_selected')}:</span>
                                        </div>
                                        <p className="text-sm text-success mt-1">
                                            {selectedFile.name} ({(selectedFile.size / 1024 / 1024).toFixed(2)} {t('settings.data_management.mb')})
                                        </p>
                                    </div>
                                )}
                            </div>
                        </div>

                        <div className="space-y-4">
                            <div>
                                <h4 className="font-medium mb-3">{t('settings.data_management.import_process')}</h4>
                                <div className="space-y-2 text-sm text-muted-foreground">
                                    <div className="flex items-center gap-2">
                                        <div className="w-1.5 h-1.5 bg-primary rounded-full"></div>
                                        <span>{t('settings.data_management.file_validation_and_structure_check')}</span>
                                    </div>
                                    <div className="flex items-center gap-2">
                                        <div className="w-1.5 h-1.5 bg-primary rounded-full"></div>
                                        <span>{t('settings.data_management.current_data_backup_and_removal')}</span>
                                    </div>
                                    <div className="flex items-center gap-2">
                                        <div className="w-1.5 h-1.5 bg-primary rounded-full"></div>
                                        <span>{t('settings.data_management.import_new_data_with_id_mapping')}</span>
                                    </div>
                                    <div className="flex items-center gap-2">
                                        <div className="w-1.5 h-1.5 bg-primary rounded-full"></div>
                                        <span>{t('settings.data_management.data_integrity_verification')}</span>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>

                    <div className="border-t pt-4">
                        <div className="flex flex-col sm:flex-row gap-3">
                            <Button
                                onClick={handleExportData}
                                disabled={exportMutation.isPending || importMutation.isPending}
                                variant="outline"
                                size="lg"
                            >
                                {exportMutation.isPending ? (
                                    <>
                                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                                        {t('settings.data_management.creating_backup')}
                                    </>
                                ) : (
                                    <>
                                        <Download className="mr-2 h-4 w-4" />
                                        {t('settings.data_management.backup_current_data_first')}
                                    </>
                                )}
                            </Button>

                            <Button
                                onClick={handleImportData}
                                disabled={importMutation.isPending || !selectedFile}
                                variant="destructive"
                                size="lg"
                            >
                                {importMutation.isPending ? (
                                    <>
                                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                                        {t('settings.data_management.importing_data')}
                                    </>
                                ) : (
                                    <>
                                        <Upload className="mr-2 h-4 w-4" />
                                        {t('settings.data_management.import_and_replace_data')}
                                    </>
                                )}
                            </Button>
                        </div>
                        <p className="text-xs text-muted-foreground mt-2">
                            {t('settings.data_management.recommended_backup_hint')}
                        </p>
                    </div>
                </ProfessionalCardContent>
            </ProfessionalCard>

            {/* Best Practices Section */}
            <ProfessionalCard>
                <ProfessionalCardHeader>
                    <ProfessionalCardTitle className="flex items-center gap-2">
                        <span className="text-lg">💡</span>
                        {t('settings.data_management.best_practices_and_tips')}
                    </ProfessionalCardTitle>
                </ProfessionalCardHeader>
                <ProfessionalCardContent>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                        <div>
                            <h4 className="font-medium mb-3 text-foreground">{t('settings.data_management.recommended_practices')}</h4>
                            <ul className="space-y-2 text-sm text-muted-foreground">
                                <li className="flex items-start gap-2">
                                    <span className="text-success mt-0.5">•</span>
                                    <span>{t('settings.data_management.create_regular_backups')}</span>
                                </li>
                                <li className="flex items-start gap-2">
                                    <span className="text-success mt-0.5">•</span>
                                    <span>{t('settings.data_management.always_backup_before_importing')}</span>
                                </li>
                                <li className="flex items-start gap-2">
                                    <span className="text-success mt-0.5">•</span>
                                    <span>{t('settings.data_management.store_backup_files_in_multiple_safe_locations')}</span>
                                </li>
                                <li className="flex items-start gap-2">
                                    <span className="text-success mt-0.5">•</span>
                                    <span>{t('settings.data_management.test_imports_in_a_separate_environment_first')}</span>
                                </li>
                            </ul>
                        </div>

                        <div>
                            <h4 className="font-medium mb-3 text-foreground">{t('settings.data_management.technical_information')}</h4>
                            <ul className="space-y-2 text-sm text-muted-foreground">
                                <li className="flex items-start gap-2">
                                    <span className="text-primary mt-0.5">•</span>
                                    <span>{t('settings.data_management.sqlite_files_can_be_opened_with_db_browser')}</span>
                                </li>
                                <li className="flex items-start gap-2">
                                    <span className="text-primary mt-0.5">•</span>
                                    <span>{t('settings.data_management.data_can_be_used_programmatically_in_custom_applications')}</span>
                                </li>
                                <li className="flex items-start gap-2">
                                    <span className="text-primary mt-0.5">•</span>
                                    <span>{t('settings.data_management.import_validates_file_structure_before_processing')}</span>
                                </li>
                                <li className="flex items-start gap-2">
                                    <span className="text-primary mt-0.5">•</span>
                                    <span>{t('settings.data_management.new_invoice_numbers_are_generated_to_avoid_conflicts')}</span>
                                </li>
                            </ul>
                        </div>
                    </div>
                </ProfessionalCardContent>
            </ProfessionalCard>
            {confirmDialog}
        </div>
    );
};
