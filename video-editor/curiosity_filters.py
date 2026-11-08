"""Final picture treatment for curiosity videos, without project branding."""

def picture_filters(subtitle, duration):
    return f"scale=720:1280,subtitles={subtitle}:force_style='FontSize=16,MarginV=45,Outline=2',fade=t=out:st={duration-0.6}:d=0.6"