/**
 * The building blocks every settings page is made of, so that a row, a note, a
 * link or a copyable URL looks and behaves the same everywhere.
 */
import React, { useId } from 'react';
import { Monitor, Volume2 } from 'lucide-react';
import { Button } from '../ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card';
import { Input } from '../ui/input';
import { Label } from '../ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { Switch } from '../ui/switch';
import { FieldRow } from '../sections/shared';
import { copyText } from '../../lib/clipboard';
import type { PageId, SectionProps } from '../sections/types';

export const SettingsPage: React.FC<{ title: string; description: string; children: React.ReactNode }> = ({
  title,
  description,
  children,
}) => (
  <div className="space-y-6">
    <header className="space-y-1">
      <h2 className="text-lg font-semibold">{title}</h2>
      <p className="text-xs text-muted-foreground">{description}</p>
    </header>
    {children}
  </div>
);

export const SettingsCard: React.FC<{
  title: string;
  description?: React.ReactNode;
  /** A card for settings most people never need to touch. */
  detail?: boolean;
  children: React.ReactNode;
}> = ({ title, description, detail, children }) => {
  const note = description && <p className="text-xs text-muted-foreground">{description}</p>;

  // Closed until asked for, so that the everyday settings stay in view.
  if (detail) {
    return (
      <details className="rounded-lg border border-border/50 bg-card/50">
        <summary className="cursor-pointer p-6 font-semibold text-muted-foreground">{title}</summary>
        <CardContent className="space-y-4">
          {note}
          {children}
        </CardContent>
      </details>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {note}
      </CardHeader>
      <CardContent className="space-y-4">{children}</CardContent>
    </Card>
  );
};

/** Tries something out: a speaker when it is heard, a screen when it is shown. */
export const TestButton: React.FC<React.ComponentProps<typeof Button> & { shows?: boolean }> = ({
  shows,
  children,
  ...props
}) => {
  const Icon = shows ? Monitor : Volume2;
  return (
    <Button type="button" variant="outline" size="sm" {...props}>
      <Icon className="h-3.5 w-3.5" aria-hidden />
      {children}
    </Button>
  );
};

/** Things to know about an OBS source, folded away so the settings come first. */
export const ObsNotes: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <details className="text-xs text-muted-foreground">
    <summary className="cursor-pointer">OBS の注意</summary>
    <ul className="list-disc pl-4 pt-2 space-y-1">{children}</ul>
  </details>
);

export const Hint: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <p className="text-xs text-muted-foreground">{children}</p>
);

export const Subheading: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <h4 className="text-sm font-semibold border-b border-border pb-2">{children}</h4>
);

export const SwitchRow: React.FC<{
  label: string;
  hint?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}> = ({ label, hint, checked, disabled, onChange }) => {
  const id = useId();
  return (
    <div className="flex items-center justify-between gap-4">
      <div>
        <Label htmlFor={id}>{label}</Label>
        {hint && <p className="text-xs text-muted-foreground mt-0.5">{hint}</p>}
      </div>
      <Switch id={id} checked={checked} disabled={disabled} onCheckedChange={onChange} />
    </div>
  );
};

export const SelectRow: React.FC<{
  label: string;
  hint?: string;
  value: string | undefined;
  options: ReadonlyArray<{ value: string; label: string }>;
  placeholder?: string;
  disabled?: boolean;
  /** A button beside the select, such as one that fetches the options. */
  action?: React.ReactNode;
  onChange: (value: string) => void;
}> = ({ label, hint, value, options, placeholder, disabled, action, onChange }) => {
  const id = useId();
  return (
    <FieldRow label={label} htmlFor={id}>
      <div className="flex gap-2">
        <Select value={value} onValueChange={onChange} disabled={disabled}>
          <SelectTrigger id={id} className="flex-1">
            <SelectValue placeholder={placeholder} />
          </SelectTrigger>
          <SelectContent>
            {options.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {action}
      </div>
      {hint && <p className="text-xs text-muted-foreground mt-1">{hint}</p>}
    </FieldRow>
  );
};

type InputRowProps = Omit<React.ComponentProps<typeof Input>, 'onChange'> & {
  label: string;
  hint?: string;
};

const InputRow: React.FC<InputRowProps & { onChange: (e: React.ChangeEvent<HTMLInputElement>) => void }> = ({
  label,
  hint,
  ...input
}) => {
  const id = useId();
  return (
    <FieldRow label={label} htmlFor={id}>
      <Input id={id} {...input} />
      {hint && <p className="text-xs text-muted-foreground mt-1">{hint}</p>}
    </FieldRow>
  );
};

export const TextRow: React.FC<InputRowProps & { onChange: (value: string) => void }> = ({ onChange, ...props }) => (
  <InputRow {...props} onChange={(e) => onChange(e.target.value)} />
);

export const NumberRow: React.FC<InputRowProps & { onChange: (value: number) => void }> = ({ onChange, ...props }) => (
  <InputRow type="number" {...props} onChange={(e) => onChange(Number(e.target.value))} />
);

/** A comma-separated list edited as text. */
export const ListRow: React.FC<
  Omit<InputRowProps, 'value'> & { value: string[]; onChange: (value: string[]) => void }
> = ({ value, onChange, ...props }) => (
  <InputRow
    {...props}
    value={value.join(', ')}
    onChange={(e) => onChange(e.target.value.split(',').map((s) => s.trim()).filter(Boolean))}
  />
);

/** A line that says why another page matters here, with the way there. */
export const PageLink: React.FC<{
  to: PageId;
  label: string;
  onNavigate?: (page: PageId) => void;
  children: React.ReactNode;
}> = ({ to, label, onNavigate, children }) => (
  <p className="text-xs text-muted-foreground">
    {children}{' '}
    <button type="button" className="underline text-primary" onClick={() => onNavigate?.(to)}>
      {label}
    </button>
  </p>
);

export const CopyUrlRow: React.FC<{
  label: string;
  url: string;
  setStatus: SectionProps['setStatus'];
}> = ({ label, url, setStatus }) => {
  const copy = async () => {
    const copied = await copyText(url);
    setStatus(
      copied
        ? { message: `${label}の URL をコピーしました`, type: 'success' }
        : { message: 'コピーに失敗しました。URL を手動でコピーしてください。', type: 'error' }
    );
  };
  return (
    <div className="flex items-center gap-2">
      <Label className="w-28 shrink-0 text-xs">{label}</Label>
      <code className="flex-1 truncate rounded bg-muted px-2 py-1 text-xs font-mono">{url}</code>
      <Button type="button" variant="outline" size="sm" aria-label={`${label}の URL をコピー`} onClick={() => void copy()}>
        コピー
      </Button>
    </div>
  );
};
