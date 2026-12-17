#!/usr/bin/python3

import re
import os
import glob
import argparse

class EpisodeInfo:
    def __init__(self, file_path):
        self.file_path = file_path
        self.title = None
        self.season = None
        self.episode = None
        self.quality = None

def map_episode_info(file_path: str):
    extension = os.path.splitext(file_path)[1]
    if extension not in ['.avi', '.mkv']:
        return None
    
    info = EpisodeInfo(file_path)
    
    tokens = os.path.basename(file_path).split(' - ')

    info.title = ''
    info.season = '1'
    info.episode = ''
    info.quality = ''
    
    return info

def write_nfo_file(file_path, episode_info):
    extension = os.path.splitext(file_path)[1]
    nfo_file_path = file_path.replace(extension, '.nfo')
    with open(nfo_file_path, 'w') as f:
        f.write(rf'''
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<episodedetails>
    <title>{episode_info.title}</title>
    <season>{episode_info.season}</season>
    <episode>{episode_info.episode}</episode>
    <lockdata>true</lockdata>
    <plot>TODO.</plot>
    <genre>Animation</genre>
    <studio>TODO</studio>
</episodedetails>''')

def main():
    arg_parser = argparse.ArgumentParser(description='Deploy show to movie backlog')
    arg_parser.add_argument('--src_dir', help='Directory containing the show files', required=True)
    arg_parser.add_argument('--dst_dir', help='Directory containing the show files', required=True)
    arg_parser.add_argument('--name', help='Name of the show', required=True)
    arg_parser.add_argument('--dry-run', action='store_true', help='Perform a dry run without actually moving files')
    args = arg_parser.parse_args()

    if not os.path.isdir(args.src_dir):
        print(f'Error: {args.src_dir} is not a valid directory.')
        return

    show_dir = os.path.join(args.dst_dir, args.name)
    if not args.dry_run and not os.path.isdir(show_dir):
        os.mkdir(show_dir)

    for file_path in glob.glob(os.path.join(glob.escape(args.src_dir), '**', '*'), recursive=True):
        if 'sample' in file_path.lower():
            continue

        episode_info = map_episode_info(file_path)
        if episode_info is None:
            print(f'Could not map episode info for file: {file_path}')
            continue

        season_dir = os.path.join(show_dir, f'Season {episode_info.season}')
        if not args.dry_run and not os.path.isdir(season_dir):
            os.mkdir(season_dir)

        extension = os.path.splitext(file_path)[1]
        episode_filename = f'{args.name} - S{episode_info.season.zfill(2)}E{episode_info.episode.zfill(3)} - {episode_info.title} [{episode_info.quality}]{extension}'
        dest_file_path = os.path.join(season_dir, episode_filename)

        print(f'Creating hard link:\n\tsrc: {file_path} \n\tdst: {dest_file_path}')
        if not args.dry_run:
            os.link(file_path, dest_file_path)
            write_nfo_file(dest_file_path, episode_info)

    if not args.dry_run:
        with open(os.path.join(show_dir, 'tvshow.nfo'), 'w') as f:
            f.write(rf'''
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<tvshow>
    <title>{args.name}</title>
    <originaltitle>{args.name}</originaltitle>
    <lockdata>true</lockdata>
    <plot>TODO.</plot>
    <genre>Animation</genre>
    <studio>TODO</studio>
</tvshow>''')

def remove_metadata():
    path = ''

    count = 0
    for metadata in glob.glob(os.path.join(path, 'Season *', '*'), recursive=True):
        file_name, extension = os.path.splitext(os.path.basename(metadata))

        if os.path.basename(metadata) == 'season.nfo':
            continue  # Skip the season.nfo file

        
        if extension not in ['.nfo', '.jpg']:
            continue

        print(f'Processing metadata file: {os.path.basename(metadata)}')

        os.remove(metadata)
        count += 1

    print(f'Removed {count} metadata files in {path}.')

if __name__ == "__main__":
    main()