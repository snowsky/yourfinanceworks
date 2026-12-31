import * as React from "react";
import { Slot, Slottable } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { buttonClasses, cn } from "@/lib/utils";
import { Loader2 } from "lucide-react";

const professionalButtonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg text-sm font-medium transition-[color,background-color,border-color,box-shadow,transform] duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground shadow hover:bg-primary/90 hover:shadow-md active:scale-[0.96]",
        destructive: "bg-destructive text-destructive-foreground shadow hover:bg-destructive/90 hover:shadow-md active:scale-[0.96]",
        outline: "border border-input bg-background shadow-sm hover:bg-accent hover:text-accent-foreground hover:shadow-md active:scale-[0.96]",
        secondary: "bg-secondary text-secondary-foreground shadow hover:bg-secondary/80 hover:shadow-md active:scale-[0.96]",
        ghost: "hover:bg-accent hover:text-accent-foreground active:scale-[0.96]",
        link: "text-primary underline-offset-4 hover:underline",

        // Professional variants
        // Solid on purpose: fading the fill dropped the label below 4.5:1 contrast.
        gradient: "bg-primary text-primary-foreground shadow-lg hover:shadow-xl active:scale-[0.96]",
        success: "bg-success text-success-foreground shadow hover:bg-success/90 hover:shadow-md active:scale-[0.96]",
        warning: "bg-warning text-warning-foreground shadow hover:bg-warning/90 hover:shadow-md active:scale-[0.96]",
        glass: "bg-background/80 backdrop-blur-sm border border-border/50 shadow-lg hover:bg-background/90 hover:shadow-xl active:scale-[0.96]",
        minimal: "text-foreground hover:bg-muted/50 active:scale-[0.96]",
      },
      size: {
        default: "h-9 px-4 py-2",
        sm: "h-8 rounded-md px-3 text-xs",
        lg: "h-10 rounded-lg px-8",
        xl: "h-12 rounded-xl px-10 text-base",
        icon: "h-9 w-9",
        "icon-sm": "h-8 w-8 rounded-md",
        "icon-lg": "h-10 w-10 rounded-lg",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
);

export interface ProfessionalButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
  VariantProps<typeof professionalButtonVariants> {
  asChild?: boolean;
  loading?: boolean;
  leftIcon?: React.ReactNode;
  rightIcon?: React.ReactNode;
}

const ProfessionalButton = React.forwardRef<HTMLButtonElement, ProfessionalButtonProps>(
  ({ className, variant, size, asChild = false, loading = false, leftIcon, rightIcon, children, disabled, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";

    return (
      <Comp
        className={buttonClasses(professionalButtonVariants({ variant, size }), className)}
        ref={ref}
        disabled={disabled || loading}
        {...props}
      >
        {loading && <Loader2 className="h-4 w-4 animate-spin" />}
        {!loading && leftIcon && <span className="flex-shrink-0">{leftIcon}</span>}
        <Slottable>{children}</Slottable>
        {!loading && rightIcon && <span className="flex-shrink-0">{rightIcon}</span>}
      </Comp>
    );
  }
);

ProfessionalButton.displayName = "ProfessionalButton";

// Button Group Component
interface ButtonGroupProps extends React.HTMLAttributes<HTMLDivElement> {
  orientation?: 'horizontal' | 'vertical';
  size?: 'sm' | 'default' | 'lg';
}

const ButtonGroup = React.forwardRef<HTMLDivElement, ButtonGroupProps>(
  ({ className, orientation = 'horizontal', size = 'default', children, ...props }, ref) => {
    const orientationStyles = {
      horizontal: "flex-row [&>*:not(:first-child)]:ml-[-1px] [&>*:not(:first-child)]:rounded-l-none [&>*:not(:last-child)]:rounded-r-none",
      vertical: "flex-col [&>*:not(:first-child)]:mt-[-1px] [&>*:not(:first-child)]:rounded-t-none [&>*:not(:last-child)]:rounded-b-none"
    };

    return (
      <div
        className={cn(
          "inline-flex",
          orientationStyles[orientation],
          className
        )}
        ref={ref}
        {...props}
      >
        {children}
      </div>
    );
  }
);

ButtonGroup.displayName = "ButtonGroup";

export { ProfessionalButton, ButtonGroup, professionalButtonVariants };