<?php
declare(strict_types=1);

// Local-filesystem counterpart of 02_hiFTPCleaner_v4.py. PHP 8.1+ CLI.
if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit('CLI only');
}

function report(string $event, array $data = []): void
{
    echo json_encode(['event' => $event] + $data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR), PHP_EOL;
}

function entries(string $path): array
{
    $items = scandir($path);
    if ($items === false) {
        throw new RuntimeException("Cannot list: $path");
    }
    return array_values(array_diff($items, ['.', '..']));
}

// Check every component, including when the leaf itself is not a symlink.
function safePath(string $path, string $root): void
{
    $cursor = $path;
    while (true) {
        if (is_link($cursor)) {
            throw new RuntimeException("Symlinks are not supported: $cursor");
        }
        if ($cursor === $root) {
            return;
        }
        $parent = dirname($cursor);
        if ($parent === $cursor) {
            throw new RuntimeException("Path outside root: $path");
        }
        $cursor = $parent;
    }
}

function dateFolder(string $name): ?DateTimeImmutable
{
    if (!preg_match('/^(?:[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2})$/D', $name)) {
        if (ctype_digit(str_replace('-', '', $name))) {
            throw new RuntimeException("Invalid date folder: $name");
        }
        return null;
    }
    $compact = str_replace('-', '', $name);
    $date = DateTimeImmutable::createFromFormat('!Ymd', $compact, new DateTimeZone('UTC'));
    if ($date === false || $date->format('Ymd') !== $compact || substr($compact, 0, 4) === '0000') {
        throw new RuntimeException("Invalid date folder: $name");
    }
    return $date;
}

function cleanProject(string $project, bool $apply): void
{
    safePath($project, dirname($project));
    $project = realpath($project);
    if ($project === false || !is_dir($project)) {
        throw new RuntimeException('Project directory does not exist');
    }
    $configPath = $project . DIRECTORY_SEPARATOR . 'cleaner.json';
    safePath($configPath, $project);
    $text = file_get_contents($configPath);
    if ($text === false) {
        throw new RuntimeException("Cannot read: $configPath");
    }
    $config = json_decode($text, true, 512, JSON_THROW_ON_ERROR);
    if (!is_array($config) || array_diff(array_keys($config), ['enabled', 'keep_days', 'media_dir', 'cameras'])) {
        throw new RuntimeException('Unknown configuration fields or invalid configuration');
    }
    if (!is_bool($config['enabled'] ?? null)) {
        throw new RuntimeException('enabled must be a boolean');
    }
    if (!$config['enabled']) {
        report('disabled', ['project' => $project]);
        return;
    }
    $window = $config['keep_days'] ?? null;
    if (!is_int($window) || $window < 1 || $window > 3652059) {
        throw new RuntimeException('keep_days must be a positive integer (at most 3652059)');
    }
    $relative = $config['media_dir'] ?? null;
    if (!is_string($relative) || $relative === '' || preg_match('~(^[/\\\\]|^[A-Za-z]:|(^|[/\\\\])\.\.([/\\\\]|$))~', $relative)) {
        throw new RuntimeException('media_dir must be a relative path inside the project');
    }
    $media = $project;
    foreach (preg_split('~[/\\\\]+~', $relative) as $part) {
        if ($part === '.' || $part === '') {
            continue;
        }
        $media .= DIRECTORY_SEPARATOR . $part;
        safePath($media, $project);
    }
    if (!is_dir($media)) {
        throw new RuntimeException("Media directory does not exist: $media");
    }
    $cameraNames = null;
    if (array_key_exists('cameras', $config)) {
        $cameraNames = $config['cameras'];
        if (!is_array($cameraNames) || !array_is_list($cameraNames) || $cameraNames === []) {
            throw new RuntimeException('cameras must be a non-empty list of directory names');
        }
        foreach ($cameraNames as $camera) {
            if (!is_string($camera) || $camera === '' || in_array($camera, ['.', '..', '.cache'], true)
                || strpbrk($camera, "/\\\0\r\n") !== false) {
                throw new RuntimeException('Invalid camera directory name');
            }
            $cameraPath = $media . DIRECTORY_SEPARATOR . $camera;
            safePath($cameraPath, $project);
            if (!is_dir($cameraPath)) {
                throw new RuntimeException("Configured camera does not exist: $cameraPath");
            }
        }
        if (count(array_unique($cameraNames)) !== count($cameraNames)) {
            throw new RuntimeException('Duplicate camera directory name');
        }
    }
    $lockPath = $project . DIRECTORY_SEPARATOR . '.hiFTPCleaner.lock';
    safePath($lockPath, $project);
    $lock = fopen($lockPath, 'c');
    if ($lock === false) {
        throw new RuntimeException('Cannot open project lock');
    }
    try {
        if (!flock($lock, LOCK_EX | LOCK_NB)) {
            report('locked', ['project' => $project]);
            return;
        }
        $days = [];
        $latest = null;
        foreach ($cameraNames ?? entries($media) as $camera) {
            if ($camera === '.cache') {
                continue;
            }
            $cameraPath = $media . DIRECTORY_SEPARATOR . $camera;
            safePath($cameraPath, $project);
            if (!is_dir($cameraPath)) {
                continue;
            }
            $count = 0;
            foreach (entries($cameraPath) as $name) {
                $path = $cameraPath . DIRECTORY_SEPARATOR . $name;
                safePath($path, $project);
                if (!is_dir($path)) {
                    continue;
                }
                $date = dateFolder($name);
                if ($date !== null) {
                    $days[] = ['path' => $path, 'date' => $date, 'camera' => $cameraPath];
                    $latest = $latest === null || $date > $latest ? $date : $latest;
                    ++$count;
                }
            }
            report('camera', ['project' => $project, 'path' => $cameraPath, 'days' => $count]);
        }
        if ($latest === null) {
            report('empty', ['project' => $project]);
            return;
        }
        $first = $latest->sub(new DateInterval('P' . ($window - 1) . 'D'));
        report('window', ['project' => $project, 'latest' => $latest->format('Y-m-d'),
            'first' => $first->format('Y-m-d'), 'keep_days' => $window, 'apply' => $apply]);

        // Validate the complete deletion plan before deleting any media.
        $plan = [];
        foreach ($days as $day) {
            if ($day['date'] >= $first && $day['date'] <= $latest) {
                continue;
            }
            $files = [];
            foreach (entries($day['path']) as $folder) {
                $folderPath = $day['path'] . DIRECTORY_SEPARATOR . $folder;
                safePath($folderPath, $project);
                if (!is_dir($folderPath)) {
                    throw new RuntimeException("Expected a day subdirectory: $folderPath");
                }
                foreach (entries($folderPath) as $file) {
                    $filePath = $folderPath . DIRECTORY_SEPARATOR . $file;
                    safePath($filePath, $project);
                    if (!is_file($filePath)) {
                        throw new RuntimeException("Expected a regular media file: $filePath");
                    }
                    $files[] = $filePath;
                }
            }
            $day['files'] = $files;
            $plan[] = $day;
        }
        $deleted = 0;
        foreach ($plan as $day) {
            report('day', ['project' => $project, 'path' => $day['path'], 'date' => $day['date']->format('Y-m-d')]);
            foreach ($day['files'] as $file) {
                if ($apply) {
                    clearstatcache();
                    safePath($file, $project);
                    if (!unlink($file)) {
                        throw new RuntimeException("Cannot delete: $file");
                    }
                    ++$deleted;
                }
                report($apply ? 'deleted' : 'would_delete', ['path' => $file]);
            }
            if ($apply) {
                // Match the original: only these empty subfolders are removed.
                foreach ([$day['path'] . DIRECTORY_SEPARATOR . 'images',
                    $day['path'] . DIRECTORY_SEPARATOR . 'record', $day['path'], $day['camera']] as $dir) {
                    clearstatcache();
                    safePath($dir, $project);
                    if (is_dir($dir) && entries($dir) === [] && !rmdir($dir)) {
                        throw new RuntimeException("Cannot remove empty directory: $dir");
                    }
                }
            }
        }
        report('done', ['project' => $project, 'selected_days' => count($plan), 'deleted_files' => $deleted]);
    } finally {
        fclose($lock);
    }
}

function main(array $args): int
{
    $apply = false;
    $mode = null;
    $path = null;
    for ($i = 1; $i < count($args); ++$i) {
        if ($args[$i] === '--help') {
            echo "php hiFTPCleaner.php (--project PATH | --projects-root PATH) [--apply]\nDefault: dry run. Each project needs cleaner.json.\n";
            return 0;
        }
        if ($args[$i] === '--apply') {
            $apply = true;
        } elseif (in_array($args[$i], ['--project', '--projects-root'], true) && $mode === null && isset($args[$i + 1])) {
            $mode = $args[$i];
            $path = $args[++$i];
        } else {
            throw new RuntimeException('Invalid arguments; use --help');
        }
    }
    if ($mode === null || $path === '' || !is_dir($path)) {
        throw new RuntimeException('Specify --project PATH or --projects-root PATH; use --help');
    }
    // Validate the supplied path before canonicalization hides symlinks.
    $absolute = realpath($path);
    $input = preg_match('~^([/\\\\]|[A-Za-z]:)~', $path) ? $path : getcwd() . DIRECTORY_SEPARATOR . $path;
    $volumeRoot = $input;
    while (dirname($volumeRoot) !== $volumeRoot) {
        $volumeRoot = dirname($volumeRoot);
    }
    safePath($input, $volumeRoot);
    $projects = [];
    if ($mode === '--project') {
        $projects[] = $absolute;
    } else {
        foreach (entries($absolute) as $name) {
            $project = $absolute . DIRECTORY_SEPARATOR . $name;
            if (is_dir($project) && file_exists($project . DIRECTORY_SEPARATOR . 'cleaner.json')) {
                $projects[] = $project;
            }
        }
    }
    $exitCode = 0;
    foreach ($projects as $project) {
        try {
            cleanProject($project, $apply);
        } catch (Throwable $error) {
            report('error', ['project' => $project, 'message' => $error->getMessage()]);
            $exitCode = 1;
        }
    }
    if ($projects === []) {
        report('no_projects', ['root' => $absolute]);
    }
    return $exitCode;
}

try {
    exit(main($argv));
} catch (Throwable $error) {
    report('error', ['message' => $error->getMessage()]);
    exit(1);
}
