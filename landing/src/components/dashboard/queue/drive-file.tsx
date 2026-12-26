/**
 * Where the whole file is, for a Drive item that a person posts by hand: the page
 * has a small preview of a photo and a still of a video. The link opens Drive,
 * which asks for the person's own access, so the words name file and folder too.
 */
export function DriveFile({ name, folder, fileRef }: { name: string; folder: string | null | undefined; fileRef: string }) {
  return (
    <p className="mt-1 text-xs text-muted-foreground wrap-anywhere">
      {`The full file is ${name}, in the ${folder ? `Google Drive folder ${folder}` : "connected Google Drive folder"}. `}
      <a
        href={`https://drive.google.com/file/d/${encodeURIComponent(fileRef)}/view`}
        target="_blank"
        rel="noopener noreferrer"
        className="underline underline-offset-2"
      >
        Open it in Google Drive
      </a>
    </p>
  );
}
