import { FileCheck2 } from "lucide-react";

import { Card, CardContent } from "@/components/ui/card";
import type { DailyBriefing } from "@/lib/api/client";

export function DailyBriefingCard({ briefing }: { briefing: DailyBriefing | null }) {
  return (
    <Card>
      <CardContent className="flex gap-3 p-4">
        <div className="rounded-lg bg-gold/10 p-2 text-gold">
          <FileCheck2 className="h-4 w-4" />
        </div>
        <div>
          <div className="text-xs font-medium text-muted-foreground">今日简报</div>
          <p className="mt-1 text-sm leading-6 text-foreground">
            {briefing?.summary || "生成后，这里会汇总今天最需要你关注的工作。"}
          </p>
        </div>
      </CardContent>
    </Card>
  );
}
