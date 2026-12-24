package com.dedmon.officeelite;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;

import java.io.File;
import java.io.FileNotFoundException;

/** Lets the camera app write its picture into the one file set aside for it, and nothing else. */
public class Files extends ContentProvider {
    static final Uri PHOTO = Uri.parse("content://com.dedmon.officeelite.files/photo.jpg");

    static File photo(android.content.Context c) {
        return new File(c.getFilesDir(), "run/photo.jpg");
    }

    @Override public boolean onCreate() {
        return true;
    }

    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!PHOTO.equals(uri))
            throw new FileNotFoundException(uri.toString());
        return ParcelFileDescriptor.open(photo(getContext()), ParcelFileDescriptor.parseMode(mode));
    }

    @Override public String getType(Uri uri) {
        return "image/jpeg";
    }

    @Override public Cursor query(Uri u, String[] p, String s, String[] a, String o) {
        return null;
    }

    @Override public Uri insert(Uri u, ContentValues v) {
        return null;
    }

    @Override public int delete(Uri u, String s, String[] a) {
        return 0;
    }

    @Override public int update(Uri u, ContentValues v, String s, String[] a) {
        return 0;
    }
}
