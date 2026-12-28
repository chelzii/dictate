"""Verified insertion into an editor captured before transcription began."""


def write_editor(editor, text):
    try:
        return editor.insert(text)
    finally:
        editor.close()


def apply_receipt(jobs, job, text, receipt):
    # Only later captures can accept this receipt. The editor validates its identity.
    if receipt:
        for other in jobs:
            if other.editor and other.started > job.started:
                other.editor.apply_receipt(receipt, text)
