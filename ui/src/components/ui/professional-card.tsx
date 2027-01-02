import * as React from "react";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardHeader, CardTitle, CardFooter } from "@/components/ui/card";
import { LucideIcon } from "lucide-react";

interface ProfessionalCardProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: 'default' | 'elevated' | 'glass' | 'gradient' | 'minimal';
  size?: 'sm' | 'md' | 'lg';
  interactive?: boolean;
}

const ProfessionalCard = React.forwardRef<HTMLDivElement, ProfessionalCardProps>(
  ({ className, variant = 'default', size = 'md', interactive = false, ...props }, ref) => {
    const variants = {
      default: "bg-card border border-border/50 shadow-sm",
      elevated: "bg-card border-0 shadow-lg shadow-black/5 ring-1 ring-border/10",
      glass: "bg-card/80 backdrop-blur-xl border border-white/10 shadow-xl",
      gradient: "bg-gradient-to-br from-card via-card to-muted/20 border border-border/30 shadow-md",
      minimal: "bg-transparent border-0 shadow-none"
    };

    const sizes = {
      sm: "p-4",
      md: "p-6",
      lg: "p-8"
    };

    const interactiveStyles = interactive
      ? "transition-[box-shadow,transform] duration-200 hover:shadow-lg hover:shadow-black/10 hover:-translate-y-0.5 cursor-pointer"
      : "";

    return (
      <div
        className={cn(
          "rounded-xl transition-colors",
          variants[variant],
          sizes[size],
          interactiveStyles,
          className
        )}
        ref={ref}
        {...props}
      />
    );
  }
);

ProfessionalCard.displayName = "ProfessionalCard";

const ProfessionalCardHeader = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={cn("flex flex-col space-y-1.5 p-6", className)}
    {...props}
  />
))
ProfessionalCardHeader.displayName = "ProfessionalCardHeader"

const ProfessionalCardTitle = React.forwardRef<
  HTMLHeadingElement,
  /** Use `as="h2"` when the card sits directly under the page title. */
  React.HTMLAttributes<HTMLHeadingElement> & { as?: "h2" | "h3" | "h4" }
>(({ className, as: Heading = "h3", ...props }, ref) => (
  <Heading
    ref={ref}
    className={cn(
      "text-2xl font-semibold leading-none tracking-tight",
      className
    )}
    {...props}
  />
))
ProfessionalCardTitle.displayName = "ProfessionalCardTitle"

const ProfessionalCardDescription = React.forwardRef<
  HTMLParagraphElement,
  React.HTMLAttributes<HTMLParagraphElement>
>(({ className, ...props }, ref) => (
  <p
    ref={ref}
    className={cn("text-sm text-muted-foreground", className)}
    {...props}
  />
))
ProfessionalCardDescription.displayName = "ProfessionalCardDescription"

const ProfessionalCardContent = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div ref={ref} className={cn("p-6 pt-0", className)} {...props} />
))
ProfessionalCardContent.displayName = "ProfessionalCardContent"

const ProfessionalCardFooter = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={cn("flex items-center p-6 pt-0", className)}
    {...props}
  />
))
ProfessionalCardFooter.displayName = "ProfessionalCardFooter"

type MetricTone = 'inflow' | 'outflow' | 'waiting' | 'overdue' | 'record' | 'neutral';

const metricToneStyles: Record<MetricTone, { card: string; icon: string }> = {
  inflow: { card: "ring-0 border border-success/30 bg-success/10", icon: "bg-success/15 text-success" },
  outflow: { card: "ring-0 border border-outflow/30 bg-outflow/10", icon: "bg-outflow/15 text-outflow" },
  waiting: { card: "ring-0 border border-warning/30 bg-warning/10", icon: "bg-warning/15 text-warning" },
  overdue: { card: "ring-0 border border-destructive/45 bg-destructive/10", icon: "bg-destructive/15 text-destructive" },
  record: { card: "ring-0 border border-info/30 bg-info/10", icon: "bg-info/15 text-info" },
  neutral: { card: "ring-0 border border-border bg-card", icon: "bg-muted text-muted-foreground" },
};

interface MetricCardProps {
  title: string;
  value: React.ReactNode;
  change?: {
    value: number;
    type: 'increase' | 'decrease' | 'neutral';
    /** Whether the change is good news. Defaults to increase = good, decrease = bad. */
    tone?: 'good' | 'bad' | 'neutral';
  };
  icon?: LucideIcon;
  description?: string;
  variant?: 'default' | 'success' | 'warning' | 'danger';
  loading?: boolean;
  className?: string;
  /** Colors the whole card and its icon by what the number means. Replaces `variant`. */
  tone?: MetricTone;
  /** Makes the card clickable; without it the card is static (no hover lift or pointer). */
  onClick?: React.MouseEventHandler<HTMLDivElement>;
}

const MetricCard = React.forwardRef<HTMLDivElement, MetricCardProps>(
  ({ title, value, change, icon: Icon, description, variant = 'default', loading = false, className, tone, onClick }, ref) => {
    const variantStyles = {
      default: "border-l-4 border-l-primary bg-primary/5",
      success: "border-l-4 border-l-success bg-success/5",
      warning: "border-l-4 border-l-warning bg-warning/5",
      danger: "border-l-4 border-l-destructive bg-destructive/5"
    };

    const changeColors = {
      good: "text-success bg-success/10",
      bad: "text-destructive bg-destructive/10",
      neutral: "text-muted-foreground bg-muted"
    };
    const changeTone = change?.value === 0 ? 'neutral' : change?.tone
      ?? (change?.type === 'increase' ? 'good' : change?.type === 'decrease' ? 'bad' : 'neutral');
    const toneStyle = tone ? metricToneStyles[tone] : undefined;

    if (loading) {
      return (
        <ProfessionalCard variant="elevated" className="animate-pulse">
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <div className="h-4 bg-muted rounded w-24"></div>
              <div className="h-8 w-8 bg-muted rounded-lg"></div>
            </div>
            <div className="h-8 bg-muted rounded w-32"></div>
            <div className="h-3 bg-muted rounded w-40"></div>
          </div>
        </ProfessionalCard>
      );
    }

    return (
      <ProfessionalCard
        variant="elevated"
        className={cn("group", onClick && "hover:shadow-xl", toneStyle ? cn("shadow-none", toneStyle.card) : variantStyles[variant], className)}
        interactive={!!onClick}
        onClick={onClick}
        {...(onClick && {
          role: "button",
          tabIndex: 0,
          onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              e.currentTarget.click();
            }
          },
        })}
        ref={ref}
      >
        <div className="space-y-4">
          {/* min-h matches the icon box and leading-4 fits two lines in it, so a
              wrapped title does not push its value below the neighbouring cards */}
          <div className="flex min-h-8 items-center justify-between gap-2">
            <h3 className={cn(
              "text-sm font-medium leading-4 transition-colors",
              toneStyle ? "text-foreground/80" : "text-muted-foreground group-hover:text-foreground"
            )}>
              {title}
            </h3>
            {Icon && (
              <div className={cn(
                "p-2 rounded-lg transition-colors",
                toneStyle ? toneStyle.icon : "bg-background/50 text-muted-foreground group-hover:bg-background"
              )}>
                <Icon className="h-4 w-4" />
              </div>
            )}
          </div>

          <div className="space-y-2">
            <div className="text-2xl font-bold tracking-tight">{value}</div>

            {change && (
              <div className={cn(
                "inline-flex items-center px-2 py-1 rounded-full text-xs font-medium",
                changeColors[changeTone],
                toneStyle && "bg-card"
              )}>
                {change.type === 'increase' ? '↗' : change.type === 'decrease' ? '↘' : '→'}
                {Math.abs(change.value)}%
              </div>
            )}

            {description && (
              <p className={cn("text-xs leading-relaxed", toneStyle ? "text-foreground/75" : "text-muted-foreground")}>{description}</p>
            )}
          </div>
        </div>
      </ProfessionalCard>
    );
  }
);

MetricCard.displayName = "MetricCard";

export {
  ProfessionalCard,
  ProfessionalCardHeader,
  ProfessionalCardTitle,
  ProfessionalCardDescription,
  ProfessionalCardContent,
  ProfessionalCardFooter,
  MetricCard
};