<?php

declare(strict_types=1);

$archive = new ZipArchive();
if ($archive->open($argv[1], ZipArchive::CREATE | ZipArchive::OVERWRITE) !== true) {
    throw new RuntimeException('Unable to open the application archive.');
}

$files = new RecursiveIteratorIterator(
    new RecursiveDirectoryIterator('.', FilesystemIterator::SKIP_DOTS),
);

foreach ($files as $file) {
    $path = $file->getPathname();
    if ($file->isLink() || ! $file->isFile() || ! $archive->addFile($path, substr($path, 2))) {
        throw new RuntimeException("Unable to archive {$path}.");
    }
}

if (! $archive->close()) {
    throw new RuntimeException('Unable to finish the application archive.');
}
