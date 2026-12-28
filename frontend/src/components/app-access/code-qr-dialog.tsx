"use client";

import { QRCodeSVG } from "qrcode.react";

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { prettyCode } from "@/lib/app-code";

/** The code as a QR for a member standing at the desk with the app open. */
export function CodeQrDialog({
  member,
  onClose,
}: {
  member: { name: string; code: string } | null;
  onClose: () => void;
}) {
  return (
    <Dialog open={member !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{member?.name}</DialogTitle>
          <DialogDescription>Ask them to open the app and scan this.</DialogDescription>
        </DialogHeader>
        {member && (
          <div className="grid justify-items-center gap-4 pb-2">
            {/* Always black on white: scanners struggle with inverted codes. */}
            <div className="rounded-xl bg-white p-4">
              <QRCodeSVG value={member.code} size={208} title={`QR code for ${member.name}`} />
            </div>
            <p className="font-mono text-2xl font-medium tracking-wider">{prettyCode(member.code)}</p>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
