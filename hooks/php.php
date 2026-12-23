<?php
// Finds a project's classes by the autoload rules in its composer.json, so nothing has to be installed first.
(function () {
    $root = getcwd(); $c = json_decode(@file_get_contents("$root/composer.json"), true) ?: [];
    if (is_file("$root/vendor/autoload.php")) require "$root/vendor/autoload.php";
    $rules = ($c['autoload']['psr-4'] ?? []); $files = $c['autoload']['files'] ?? []; $old = $c['autoload']['psr-0'] ?? [];
    foreach (glob("$root/vendor/*/*/composer.json") ?: [] as $f) {
        if (is_file("$root/vendor/autoload.php")) break;
        $d = json_decode(file_get_contents($f), true) ?: []; $at = substr(dirname($f), strlen($root) + 1);
        foreach ($d['autoload']['psr-4'] ?? [] as $n => $p) foreach ((array)$p as $q) $rules[$n][] = "$at/$q";
        foreach ($d['autoload']['files'] ?? [] as $q) $files[] = "$at/$q";
    }
    spl_autoload_register(function ($class) use ($root, $rules, $old, $c) {
        foreach ($rules as $n => $dirs) if ($n === '' || str_starts_with($class, $n)) foreach ((array)$dirs as $d) {
            $f = "$root/" . rtrim($d, '/') . '/' . str_replace('\\', '/', substr($class, strlen($n))) . '.php'; if (is_file($f)) { require_once $f; return; }
        }
        foreach ($old as $n => $dirs) foreach ((array)$dirs as $d) { $f = "$root/" . rtrim($d, '/') . '/' . str_replace(['\\', '_'], '/', $class) . '.php'; if (is_file($f)) { require_once $f; return; } }
        foreach ($c['autoload']['classmap'] ?? [] as $d) {
            if (!is_dir("$root/$d")) continue;
            foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator("$root/$d")) as $f)
                if ($f->getExtension() === 'php' && $f->getBasename('.php') === substr(strrchr("\\$class", '\\'), 1)) { require_once $f; return; }
        }
    }, true, true);
    foreach ($files as $f) if (is_file("$root/$f")) require_once "$root/$f";
})();
