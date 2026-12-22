import React from "react";
import { useTranslation } from "react-i18next";
import {
    Database, Download, Loader2
} from "lucide-react";
import { toast } from "sonner";
import { settingsApi, getErrorMessage } from "@/lib/api";
import { Button } from "@/components/ui/button";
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
    const exportMutation = useMutation({
        mutationFn: () => settingsApi.exportData(),
        onSuccess: () => {
            toast.success(t('settings.data_management.data_exported_successfully'));
        },
        onError: (error) => {
            toast.error(getErrorMessage(error, t));
        }
    });

    const handleExportData = () => {
        if (!isAdmin) return;
        exportMutation.mutate();
    };

    return (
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
            <ProfessionalCardContent className="space-y-4">
                <p className="text-sm text-warning bg-warning/10 border border-warning/30 rounded-lg p-4">
                    {t('settings.data_management.import_unavailable')}
                </p>
                <Button
                    onClick={handleExportData}
                    disabled={!isAdmin || exportMutation.isPending}
                    variant="outline"
                    size="lg"
                >
                    {exportMutation.isPending ? (
                        <>
                            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                            {t('settings.data_management.creating_export')}
                        </>
                    ) : (
                        <>
                            <Download className="mr-2 h-4 w-4" />
                            {t('settings.data_management.export_data_button')}
                        </>
                    )}
                </Button>
            </ProfessionalCardContent>
        </ProfessionalCard>
    );
};
