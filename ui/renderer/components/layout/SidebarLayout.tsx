import React, { useLayoutEffect, useRef } from 'react';

interface SidebarLayoutProps {
  sidebar: React.ReactNode;
  children: React.ReactNode;
  /** Which page is shown: a new one starts at its top. */
  pageId?: string;
}

export const SidebarLayout: React.FC<SidebarLayoutProps> = ({ sidebar, children, pageId }) => {
  const mainRef = useRef<HTMLElement>(null);

  useLayoutEffect(() => {
    if (mainRef.current) mainRef.current.scrollTop = 0;
  }, [pageId]);

  return (
    <div className="flex h-full w-full overflow-hidden bg-background text-foreground">
      {/* Sidebar: fixed width */}
      <aside
        className="w-[160px] shrink-0 border-r border-border overflow-y-auto"
      >
        {sidebar}
      </aside>

      {/* Content area: takes remaining space, scrollable */}
      <main ref={mainRef} className="flex-1 overflow-y-auto p-6">
        {children}
      </main>
    </div>
  );
};
